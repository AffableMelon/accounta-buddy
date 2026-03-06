import gspread
import os
from datetime import datetime
import pytz

# Config
SPREADSHEET_ID = os.environ.get('SPREADSHEET_ID')
TZ = pytz.timezone('Africa/Addis_Ababa')
HEADERS = ["ChatID", "Date", "Task", "Time", "DeadlineISO", "Status", "Comment", "UpdatedAt", "CreatedAt"]

def get_sheet():
    # Requires google service account credentials
    if not os.path.exists('creds.json'):
        return None
    try:
        gc = gspread.service_account(filename='creds.json')
        sh = gc.open_by_key(SPREADSHEET_ID)
        return sh.sheet1
    except Exception as e:
        if hasattr(e, 'response'):
            print(f"Error connecting to sheets: {e} - Response Text: {e.response.text}")
        else:
            print(f"Error connecting to sheets: {e} (Type: {type(e)})")
        return None


def ensure_headers(sheet):
    if not sheet:
        return

    first_row = sheet.row_values(1)
    if not first_row:
        sheet.update('A1:I1', [HEADERS])
        return

    if first_row[:len(HEADERS)] != HEADERS:
        sheet.update('A1:I1', [HEADERS])


def _now_iso():
    return datetime.now(TZ).isoformat()


def _records_with_rows(sheet):
    records = sheet.get_all_records(expected_headers=HEADERS)
    return list(enumerate(records, start=2))

def add_task(chat_id, text, time_str, deadline_iso):
    sheet = get_sheet()
    if not sheet:
        return None

    ensure_headers(sheet)

    today = datetime.now(TZ).strftime("%Y-%m-%d")
    now_iso = _now_iso()
    # Columns: [ChatID, Date, Task, Time, DeadlineISO, Status, Comment, UpdatedAt, CreatedAt]
    sheet.append_row([str(chat_id), today, text, time_str, deadline_iso, "⏳ Pending", "", now_iso, now_iso])

    # Header in row 1, append starts from row 2.
    row_index = len(sheet.get_all_values())
    return row_index


def list_tasks(chat_id, include_completed=True):
    sheet = get_sheet()
    if not sheet:
        return []

    ensure_headers(sheet)
    rows = _records_with_rows(sheet)

    filtered = []
    for row_index, row in rows:
        if str(row.get('ChatID', '')) != str(chat_id):
            continue
        if not include_completed and str(row.get('Status', '')).strip().lower().endswith('completed'):
            continue
        row['_row'] = row_index
        filtered.append(row)

    return filtered


def get_task_by_row(chat_id, row_index):
    sheet = get_sheet()
    if not sheet:
        return None

    ensure_headers(sheet)
    try:
        row_values = sheet.row_values(int(row_index))
    except Exception:
        return None

    if not row_values:
        return None

    padded = row_values + [''] * (len(HEADERS) - len(row_values))
    task = dict(zip(HEADERS, padded[:len(HEADERS)]))

    if str(task.get('ChatID', '')) != str(chat_id):
        return None

    task['_row'] = int(row_index)
    return task


def update_task_fields(row_index, updates: dict):
    sheet = get_sheet()
    if not sheet:
        return

    ensure_headers(sheet)

    header_to_col = {name: idx + 1 for idx, name in enumerate(HEADERS)}
    updates = dict(updates or {})
    updates['UpdatedAt'] = _now_iso()

    for key, value in updates.items():
        col = header_to_col.get(key)
        if col:
            sheet.update_cell(int(row_index), col, value)


def update_task_status(row_index, new_status="✅ Completed"):
    update_task_fields(row_index, {'Status': new_status})


def update_task_time(row_index, new_time_str, new_deadline_iso):
    update_task_fields(row_index, {'Time': new_time_str, 'DeadlineISO': new_deadline_iso})


def get_task_stats(chat_id):
    tasks = list_tasks(chat_id, include_completed=True)
    now = datetime.now(TZ)

    completed = 0
    pending = 0
    overdue = 0
    current_task = None
    current_deadline = None

    for task in tasks:
        status = str(task.get('Status', '')).lower()
        deadline_iso = task.get('DeadlineISO', '')

        if 'completed' in status:
            completed += 1
            continue

        pending += 1
        try:
            deadline = datetime.fromisoformat(deadline_iso)
        except Exception:
            deadline = None

        if deadline:
            if deadline < now:
                overdue += 1

            if current_deadline is None or deadline < current_deadline:
                current_deadline = deadline
                current_task = task

    return {
        'total': len(tasks),
        'completed': completed,
        'pending': pending,
        'overdue': overdue,
        'current_task': current_task,
    }
