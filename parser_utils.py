import re
from datetime import datetime
import pytz

TZ = pytz.timezone('Africa/Addis_Ababa')

TIME_PATTERN = re.compile(
    r"\b((?:1[0-2]|0?[1-9])(?::[0-5]\d)?\s*(?:am|pm)|(?:[01]?\d|2[0-3]):[0-5]\d)\b",
    flags=re.IGNORECASE,
)

def parse_time(time_str: str) -> datetime:
    """Parses time strings like 2pm, 14:00, 2:30 PM into datetime object for today."""
    now = datetime.now(TZ)
    time_str = re.sub(r'\s+', '', time_str.lower().strip())
    
    try:
        if 'am' in time_str or 'pm' in time_str:
            if ':' in time_str:
                dt = datetime.strptime(time_str, '%I:%M%p')
            else:
                dt = datetime.strptime(time_str, '%I%p')
        else:
            if ':' in time_str:
                dt = datetime.strptime(time_str, '%H:%M')
            else:
                dt = datetime.strptime(time_str, '%H')
        
        target = now.replace(hour=dt.hour, minute=dt.minute, second=0, microsecond=0)
        if target < now:
            # If time has passed today, maybe assume tomorrow? 
            # Sticking to today for simplicity unless specified
            pass
        return target
    except ValueError:
        return None

def parse_task_line(line: str) -> dict:
    """Extracts task and one/two times from a given line.

    Returns:
        {
            'task': str,
            'time_str': str,          # kept for backward compatibility (uses last time token)
            'deadline': datetime,     # kept for backward compatibility (uses last time token)
            'start_time_str': str,
            'start_time': datetime,
            'end_time_str': str | None,
            'end_time': datetime | None,
        }
    """
    if not line or not line.strip():
        return None

    # Remove common list/check prefixes and surrounding whitespace
    cleaned_line = re.sub(r'^\s*[\-•*✔✅☑️\[\]().:]+\s*', '', line).strip()
    if not cleaned_line:
        return None

    matches = TIME_PATTERN.findall(cleaned_line)
    if not matches:
        return None
    
    # First time = start. Optional second time = explicit end.
    start_time_str = matches[0]
    end_time_str = matches[1] if len(matches) > 1 else None

    # Keep old behavior keying on the final token to avoid breaking callers.
    time_str = matches[-1]

    # Remove all time tokens and clean separators around task text.
    task_name = cleaned_line
    for t in matches:
        task_name = re.sub(re.escape(t), '', task_name, count=1, flags=re.IGNORECASE)

    task_name = re.sub(r'\b(at|by)\b', '', task_name, flags=re.IGNORECASE)
    task_name = re.sub(r'\s*[-–—:]+\s*', ' ', task_name)
    task_name = re.sub(r'\s+', ' ', task_name).strip(" .,-–—:\t")

    if not task_name:
        return None
    
    deadline = parse_time(time_str)
    if not deadline:
        return None

    start_time = parse_time(start_time_str)
    if not start_time:
        return None

    end_time = parse_time(end_time_str) if end_time_str else None
        
    return {
        'task': task_name,
        'time_str': time_str,
        'deadline': deadline,
        'start_time_str': start_time_str,
        'start_time': start_time,
        'end_time_str': end_time_str,
        'end_time': end_time,
    }
