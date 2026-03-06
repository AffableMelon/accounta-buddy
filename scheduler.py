from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ContextTypes
import datetime
import pytz

TZ = pytz.timezone('Africa/Addis_Ababa')

async def notify_15_min(context: ContextTypes.DEFAULT_TYPE):
    job = context.job
    # Payload is dict with chat_id and task_name
    chat_id = job.data['chat_id']
    task_name = job.data['task_name']
    
    await context.bot.send_message(
        chat_id=chat_id, 
        text=f"Starting soon? Your task '{task_name}' is due in 15 mins! Late is better than never."
    )

async def notify_deadline(context: ContextTypes.DEFAULT_TYPE):
    job = context.job
    chat_id = job.data['chat_id']
    task_name = job.data['task_name']
    task_id = job.data['task_id']
    
    keyboard = [
        [
            InlineKeyboardButton("✅ Done", callback_data=f"done_{task_id}"),
            InlineKeyboardButton("⏰ I'm Late", callback_data=f"late_{task_id}"),
        ],
        [
            InlineKeyboardButton("✏️ Edit Task", callback_data=f"edit_{task_id}"),
            InlineKeyboardButton("💬 Comment", callback_data=f"comment_{task_id}"),
        ],
        [InlineKeyboardButton("ℹ️ Button Info", callback_data="btn_help")],
        [InlineKeyboardButton("📋 Show All Tasks", callback_data="show_tasks")],
        [InlineKeyboardButton("🏠 Main Menu", callback_data="main_menu")],
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)
    
    await context.bot.send_message(
        chat_id=chat_id, 
        text=f"Is '{task_name}' done? 🚀",
        reply_markup=reply_markup
    )

def schedule_task(job_queue, chat_id, task_name, deadline, task_id):
    now = datetime.datetime.now(TZ)
    
    if deadline < now:
        # If deadline is in the past, adjust if needed.
        # Here we just assume it's for tomorrow.
        deadline += datetime.timedelta(days=1)
        
    time_till_deadline = (deadline - now).total_seconds()
    time_till_15_min = time_till_deadline - (15 * 60)
    
    job_data = {'chat_id': chat_id, 'task_name': task_name, 'task_id': int(task_id)}
    
    # Schedule 15 minutes before if the deadline is more than 15 mins away
    if time_till_15_min > 0:
        job_queue.run_once(notify_15_min, time_till_15_min, data=job_data, name=f"15m_{task_id}")
        
    # Schedule exactly at the deadline
    if time_till_deadline > 0:
        job_queue.run_once(notify_deadline, time_till_deadline, data=job_data, name=f"0m_{task_id}")
