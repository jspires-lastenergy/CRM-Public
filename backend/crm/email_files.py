"""Files carried in an email (pictures, PDFs, Word and Excel), kept with the staged email and moved onto the
activity when it is accepted. The same types, size limit and content checks as attachments added by hand.
Small inline images (signature logos, icons) are skipped, and nothing is fetched from the internet."""
from pathlib import PurePath
from rest_framework.exceptions import ValidationError
from .reporting import TYPES, MAX_ATTACHMENT_BYTES, checked_attachment

MAX_FILES = 10
SMALL_INLINE = 10 * 1024
EXTENSIONS = {content_type: suffix for suffix, content_type in reversed(TYPES.items())} | {'image/jpg': '.jpg', 'image/pjpeg': '.jpg'}


def keep(name, content_type, data, inline):
    """The file as {'filename', 'content_type', 'data'}, or None when it is not kept."""
    if not data or len(data) > MAX_ATTACHMENT_BYTES or (inline and len(data) < SMALL_INLINE):
        return None
    name = PurePath((name or '').replace('\\', '/')).name.strip()[:200]
    suffix = PurePath(name).suffix.lower()
    if suffix not in TYPES:
        suffix = EXTENSIONS.get((content_type or '').split(';')[0].strip().lower(), '')
        if not suffix:
            return None
        name = (PurePath(name).stem or ('image' if suffix in {'.png', '.jpg'} else 'attachment'))[:190] + suffix
    try:
        return {'filename': name, **checked_attachment(name, data)}
    except ValidationError:
        return None


def eml_files(message):
    files = []
    for part in message.walk():
        if part.is_multipart() or part.get_content_type() == 'message/rfc822':
            continue
        disposition, name = part.get_content_disposition(), part.get_filename()
        if disposition != 'attachment' and not name and part.get_content_maintype() == 'text':
            continue  # The message text itself.
        inline = disposition != 'attachment' and (disposition == 'inline' or bool(part.get('Content-ID')))
        kept = keep(name, part.get_content_type(), part.get_payload(decode=True), inline)
        if kept:
            files.append(kept)
        if len(files) >= MAX_FILES:
            break
    return files


def msg_files(ole, stream, text_of):
    """Attachments of an Outlook .msg: storages __attach_version1.0_#n with the data in 37010102."""
    files = []
    listing = ole.listdir() if hasattr(ole, 'listdir') else []
    roots = sorted({entry[0] for entry in listing if entry and entry[0].startswith('__attach_version1.0_')})
    for root in roots:
        data = stream(f'{root}/__substg1.0_37010102')
        if not data:
            continue  # An embedded message or a link, not a file.
        name = text_of(f'{root}/__substg1.0_3707') or text_of(f'{root}/__substg1.0_3704')
        inline = bool(text_of(f'{root}/__substg1.0_3712'))  # Has a Content-ID: shown inside the message body.
        kept = keep(name, text_of(f'{root}/__substg1.0_370E'), data, inline)
        if kept:
            files.append(kept)
        if len(files) >= MAX_FILES:
            break
    return files
