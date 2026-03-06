import os
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ApplicationBuilder, CommandHandler, MessageHandler, CallbackQueryHandler, filters, ContextTypes
from dotenv import load_dotenv

# Load env variables before importing local configs that rely on them
load_dotenv()

creds_json = os.environ.get("GOOGLE_CREDS_JSON")
if creds_json and not os.path.exists("creds.json"):
    with open("creds.json", "w", encoding="utf-8") as f:
        f.write(creds_json)

import pytz
from datetime import datetime, timedelta

from parser_utils import parse_task_line, parse_time
from sheets_config import (
    add_task,
    get_task_by_row,
    get_task_stats,
    list_tasks,
    update_task_fields,
    update_task_status,
    update_task_time,
)
from scheduler import schedule_task

TOKEN = os.environ.get('BOT_TOKEN')
TZ = pytz.timezone('Africa/Addis_Ababa')


def _is_true(value: str) -> bool:
    return str(value or '').strip().lower() in {'1', 'true', 'yes', 'on'}


def main_menu_keyboard():
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("📋 Show All Tasks", callback_data="show_tasks")],
            [InlineKeyboardButton("🔄 Refresh Stats", callback_data="main_menu")],
        ]
    )


def post_parse_keyboard():
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("📋 View All Tasks", callback_data="show_tasks")],
            [InlineKeyboardButton("🏠 Main Menu", callback_data="main_menu")],
        ]
    )


def status_visual(status: str):
    lower = (status or '').lower()
    if 'completed' in lower:
        return '✅ Completed'
    return '⏳ Pending'


def button_help_text():
    return "ℹ️ Buttons: ✅ Mark completed | ⏳ Mark incomplete | ✏️ Edit task | 💬 Add comment"


def render_main_menu(chat_id):
    stats = get_task_stats(chat_id)
    current = stats.get('current_task')

    current_line = "No active task right now."
    if current:
        task = current.get('Task', 'Untitled task')
        task_time = current.get('Time', '')
        current_line = f"{task} ({task_time})"

    return (
        "🏠 Main Menu\n\n"
        f"Total tasks: {stats.get('total', 0)}\n"
        f"✅ Completed: {stats.get('completed', 0)}\n"
        f"⏳ Pending: {stats.get('pending', 0)}\n"
        f"⚠️ Overdue: {stats.get('overdue', 0)}\n\n"
        f"🎯 Current focus: {current_line}"
    )


def tasks_keyboard(tasks):
    rows = []
    for task in tasks[:6]:
        row_id = task.get('_row')
        status = str(task.get('Status', '')).lower()
        if 'completed' in status:
            continue
        rows.append([
            InlineKeyboardButton(f"✅ #{row_id}", callback_data=f"done_{row_id}"),
            InlineKeyboardButton(f"✏️ #{row_id}", callback_data=f"edit_{row_id}"),
            InlineKeyboardButton(f"💬 #{row_id}", callback_data=f"comment_{row_id}"),
        ])

    rows.append([InlineKeyboardButton("ℹ️ Button Info", callback_data="btn_help")])
    rows.append([InlineKeyboardButton("🏠 Main Menu", callback_data="main_menu")])
    return InlineKeyboardMarkup(rows)


def render_tasks(chat_id):
    tasks = list_tasks(chat_id, include_completed=True)
    if not tasks:
        return "No tasks yet.", InlineKeyboardMarkup([[InlineKeyboardButton("🏠 Main Menu", callback_data="main_menu")]])

    lines = ["📋 Your Tasks", button_help_text()]
    for task in tasks:
        row_id = task.get('_row')
        status = status_visual(task.get('Status', ''))
        title = task.get('Task', '')
        start_time_str = task.get('Time', '')
        end_time_str = ''
        try:
            end_dt = datetime.fromisoformat(task.get('DeadlineISO', ''))
            end_time_str = end_dt.strftime('%I:%M%p').lstrip('0').lower()
        except Exception:
            end_time_str = ''
        # comment = task.get('Comment', '')
        # updated_at = task.get('UpdatedAt', '')

        if end_time_str and end_time_str != start_time_str:
            line = f"{status} #{row_id} {title} — {start_time_str} → {end_time_str}"
        else:
            line = f"{status} #{row_id} {title} — {start_time_str}"
        # if comment:
        #     line += f"\n   💬 {comment}"
        # if updated_at:
        #     line += f"\n   🕒 Updated: {updated_at}"
        lines.append(line)

    return "\n".join(lines), tasks_keyboard(tasks)


def clear_task_jobs(context: ContextTypes.DEFAULT_TYPE, row_id: int):
    for job in context.job_queue.get_jobs_by_name(f"15m_{row_id}"):
        job.schedule_removal()
    for job in context.job_queue.get_jobs_by_name(f"0m_{row_id}"):
        job.schedule_removal()


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(render_main_menu(update.message.chat_id), reply_markup=main_menu_keyboard())

async def parse_and_schedule(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.message.chat_id
    lines = update.message.text.split('\n')
    
    parsed_entries = []
    skipped_lines = 0
    
    for line in lines:
        parsed = parse_task_line(line)
        if parsed:
            parsed_entries.append(parsed)
        elif line.strip():
            skipped_lines += 1

    added_tasks = []
    for idx, entry in enumerate(parsed_entries):
        task_name = entry['task']
        start_time = entry['start_time']
        start_time_str = entry['start_time_str']

        # Explicit end time in same line takes priority.
        end_time = entry.get('end_time')
        end_time_str = entry.get('end_time_str')

        # If end is missing, infer from next task's start minus 20 min.
        if not end_time and idx < len(parsed_entries) - 1:
            next_start = parsed_entries[idx + 1]['start_time']
            inferred_end = next_start - timedelta(minutes=20)
            end_time = inferred_end if inferred_end > start_time else start_time
            end_time_str = end_time.strftime('%I:%M%p').lstrip('0').lower()

        # Last task without explicit end: keep start as due/deadline.
        if not end_time:
            end_time = start_time

        # Save start time in Time column and computed end in DeadlineISO.
        row_id = add_task(chat_id, task_name, start_time_str, end_time.isoformat())
        if not row_id:
            continue

        # Schedule completion reminder on end/due time.
        schedule_task(context.job_queue, chat_id, task_name, end_time, row_id)

        if entry.get('end_time'):
            added_tasks.append(f"• #{row_id} {task_name} | {start_time_str} → {end_time_str}")
        elif idx < len(parsed_entries) - 1:
            added_tasks.append(f"• #{row_id} {task_name} | {start_time_str} → {end_time_str} (inferred)")
        else:
            added_tasks.append(f"• #{row_id} {task_name} | start {start_time_str} (no end provided)")
            
    if added_tasks:
        response = "Parsed and Scheduled:\n" + "\n".join(added_tasks)
        if skipped_lines:
            response += f"\n\nIgnored {skipped_lines} line(s) with no valid time."
    else:
        response = "I couldn't parse any tasks from your message. Make sure times are formatted like '2pm' or '14:00'."
        
    await update.message.reply_text(response, reply_markup=post_parse_keyboard())


async def show_tasks(update: Update, context: ContextTypes.DEFAULT_TYPE, from_callback=False):
    chat_id = update.effective_chat.id
    text, keyboard = render_tasks(chat_id)
    if from_callback:
        await update.callback_query.edit_message_text(text=text, reply_markup=keyboard)
    else:
        await update.message.reply_text(text=text, reply_markup=keyboard)


async def show_main_menu(update: Update, context: ContextTypes.DEFAULT_TYPE, from_callback=False):
    chat_id = update.effective_chat.id
    text = render_main_menu(chat_id)
    if from_callback:
        await update.callback_query.edit_message_text(text=text, reply_markup=main_menu_keyboard())
    else:
        await update.message.reply_text(text=text, reply_markup=main_menu_keyboard())

async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    
    data = query.data
    chat_id = query.message.chat_id

    if data == "show_tasks":
        await show_tasks(update, context, from_callback=True)
        return

    if data == "main_menu":
        await show_main_menu(update, context, from_callback=True)
        return

    if data == "btn_help":
        await query.message.reply_text(button_help_text())
        return

    if data.startswith("done_"):
        row_id = int(data.split("_", 1)[1])
        task = get_task_by_row(chat_id, row_id)
        if not task:
            await query.edit_message_text("Task not found.", reply_markup=main_menu_keyboard())
            return

        update_task_status(row_id, new_status="✅ Completed")
        clear_task_jobs(context, row_id)
        await query.edit_message_text(text=f"✅ Great job finishing '{task.get('Task', 'task')}'!", reply_markup=post_parse_keyboard())
        return

    if data.startswith("late_"):
        row_id = int(data.split("_", 1)[1])
        task = get_task_by_row(chat_id, row_id)
        if not task:
            await query.edit_message_text("Task not found.", reply_markup=main_menu_keyboard())
            return

        context.user_data['awaiting_edit'] = {'field': 'time', 'row': row_id}
        await query.edit_message_text(
            text=f"Late is better than never. Send a new time for '{task.get('Task', 'task')}' (e.g. 3:30pm).",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🏠 Main Menu", callback_data="main_menu")]])
        )
        return

    if data.startswith("comment_"):
        row_id = int(data.split("_", 1)[1])
        task = get_task_by_row(chat_id, row_id)
        if not task:
            await query.edit_message_text("Task not found.", reply_markup=main_menu_keyboard())
            return

        context.user_data['awaiting_edit'] = {'field': 'comment', 'row': row_id}
        await query.edit_message_text(
            text=f"Send a comment for '{task.get('Task', 'task')}'.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🏠 Main Menu", callback_data="main_menu")]])
        )
        return

    if data.startswith("edit_"):
        row_id = int(data.split("_", 1)[1])
        task = get_task_by_row(chat_id, row_id)
        if not task:
            await query.edit_message_text("Task not found.", reply_markup=main_menu_keyboard())
            return

        keyboard = InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("📝 Edit Name", callback_data=f"editfield_name_{row_id}")],
                [InlineKeyboardButton("🕒 Edit Time", callback_data=f"editfield_time_{row_id}")],
                [InlineKeyboardButton("💬 Edit Comment", callback_data=f"editfield_comment_{row_id}")],
                [InlineKeyboardButton("⏳ Mark Pending", callback_data=f"mark_pending_{row_id}")],
                [InlineKeyboardButton("✅ Mark Completed", callback_data=f"done_{row_id}")],
                [InlineKeyboardButton("ℹ️ Button Info", callback_data="btn_help")],
                [InlineKeyboardButton("📋 Show All Tasks", callback_data="show_tasks")],
            ]
        )
        await query.edit_message_text(
            text=f"Editing task #{row_id}: {task.get('Task', '')}\n\n{button_help_text()}",
            reply_markup=keyboard
        )
        return

    if data.startswith("mark_pending_"):
        row_id = int(data.split("_", 2)[2])
        task = get_task_by_row(chat_id, row_id)
        if not task:
            await query.edit_message_text("Task not found.", reply_markup=main_menu_keyboard())
            return

        update_task_status(row_id, "⏳ Pending")
        try:
            deadline = datetime.fromisoformat(task.get('DeadlineISO'))
            clear_task_jobs(context, row_id)
            schedule_task(context.job_queue, chat_id, task.get('Task', ''), deadline, row_id)
        except Exception:
            pass

        await query.edit_message_text("Task marked as pending.", reply_markup=post_parse_keyboard())
        return

    if data.startswith("editfield_"):
        _, field, row_str = data.split("_", 2)
        row_id = int(row_str)
        task = get_task_by_row(chat_id, row_id)
        if not task:
            await query.edit_message_text("Task not found.", reply_markup=main_menu_keyboard())
            return

        context.user_data['awaiting_edit'] = {'field': field, 'row': row_id}
        prompt = {
            'name': f"Send new name for '{task.get('Task', '')}'.",
            'time': f"Send new time for '{task.get('Task', '')}' (e.g. 11:00am).",
            'comment': f"Send comment update for '{task.get('Task', '')}'.",
        }.get(field, "Send your update.")

        await query.edit_message_text(
            text=prompt,
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🏠 Main Menu", callback_data="main_menu")]])
        )
        return

async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    awaiting = context.user_data.get('awaiting_edit')
    if not awaiting:
        await parse_and_schedule(update, context)
        return

    field = awaiting.get('field')
    row_id = awaiting.get('row')
    chat_id = update.message.chat_id
    value = update.message.text.strip()
    task = get_task_by_row(chat_id, row_id)

    if not task:
        context.user_data.pop('awaiting_edit', None)
        await update.message.reply_text("Task not found.", reply_markup=main_menu_keyboard())
        return

    if field == 'time':
        parsed_deadline = parse_time(value)
        if not parsed_deadline:
            await update.message.reply_text("Could not parse that time. Try formats like 2pm, 14:00, or 11:30 am.")
            return

        update_task_time(row_id, value, parsed_deadline.isoformat())
        clear_task_jobs(context, row_id)
        schedule_task(context.job_queue, chat_id, task.get('Task', ''), parsed_deadline, row_id)
        context.user_data.pop('awaiting_edit', None)
        await update.message.reply_text(f"Updated time for '{task.get('Task', '')}' to {value}.", reply_markup=post_parse_keyboard())
        return

    if field == 'name':
        if not value:
            await update.message.reply_text("Task name cannot be empty.")
            return

        update_task_fields(row_id, {'Task': value})
        try:
            deadline = datetime.fromisoformat(task.get('DeadlineISO'))
            clear_task_jobs(context, row_id)
            schedule_task(context.job_queue, chat_id, value, deadline, row_id)
        except Exception:
            pass

        context.user_data.pop('awaiting_edit', None)
        await update.message.reply_text("Task name updated.", reply_markup=post_parse_keyboard())
        return

    if field == 'comment':
        update_task_fields(row_id, {'Comment': value})
        context.user_data.pop('awaiting_edit', None)
        await update.message.reply_text("Comment updated.", reply_markup=post_parse_keyboard())
        return

    context.user_data.pop('awaiting_edit', None)
    await update.message.reply_text("Update canceled.", reply_markup=main_menu_keyboard())

def main():
    if not TOKEN:
        print("BOT_TOKEN is not set.")
        return
        
    application = ApplicationBuilder().token(TOKEN).build()
    
    application.add_handler(CommandHandler('start', start))
    application.add_handler(CommandHandler('menu', show_main_menu))
    application.add_handler(CommandHandler('tasks', show_tasks))
    application.add_handler(MessageHandler(filters.TEXT & (~filters.COMMAND), handle_text))
    application.add_handler(CallbackQueryHandler(button_handler))

    # Web-service mode (webhook) for platforms like Render.
    # Explicit toggle: USE_WEBHOOK=true
    # Auto mode: if running on Render with PORT + RENDER_EXTERNAL_URL, webhook is enabled.
    base_url = os.environ.get('WEBHOOK_URL') or os.environ.get('RENDER_EXTERNAL_URL')
    auto_webhook = bool(os.environ.get('PORT') and os.environ.get('RENDER_EXTERNAL_URL'))
    on_render = bool(os.environ.get('RENDER') or os.environ.get('RENDER_SERVICE_ID') or os.environ.get('RENDER_INSTANCE_ID'))
    use_webhook = _is_true(os.environ.get('USE_WEBHOOK')) or auto_webhook

    # Safety: On Render web services, avoid falling back to polling accidentally.
    if on_render and os.environ.get('PORT') and not use_webhook:
        print("Detected Render web-service environment. Forcing webhook mode.")
        use_webhook = True

    if use_webhook:
        if not base_url:
            print("Webhook mode is enabled but WEBHOOK_URL/RENDER_EXTERNAL_URL is missing.")
            return

        port = int(os.environ.get('PORT', '10000'))
        webhook_path = os.environ.get('WEBHOOK_PATH', TOKEN)
        webhook_url = f"{base_url.rstrip('/')}/{webhook_path}"

        print(f"Starting webhook server on 0.0.0.0:{port}")
        print(f"Webhook URL: {webhook_url}")

        application.run_webhook(
            listen='0.0.0.0',
            port=port,
            url_path=webhook_path,
            webhook_url=webhook_url,
            drop_pending_updates=True,
        )
        return

    print("Starting polling mode...")
    application.run_polling(drop_pending_updates=True)

if __name__ == '__main__':
    main()
