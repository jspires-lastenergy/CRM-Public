"""Read an Outlook .msg file into the same fields as an EML upload.

A .msg is an OLE compound file ([MS-OXMSG]). Each message property is a stream named
__substg1.0_<property id><type>; fixed-size values such as dates sit in __properties_version1.0.
Only the fields Email Staging needs are read, plus attached files (crm/email_files.py); embedded messages are ignored.
"""
import io
import struct
from datetime import datetime, timedelta, timezone
from email import policy
from email.parser import Parser
from email.utils import parseaddr, parsedate_to_datetime

MAX_STREAM = 4 * 1024 * 1024
SUBJECT, BODY, HTML, HEADERS, MESSAGE_ID = '0037', '1000', '1013', '007D', '1035'
SENDER_SMTP, SENDER_EMAIL, SENT_AS_EMAIL = '5D01', '0C1F', '0065'
SUBMITTED, DELIVERED = 0x0039, 0x0E06


def stream(ole, name):
    if not ole.exists(name):
        return None
    if ole.get_size(name) > MAX_STREAM:
        raise ValueError('Message property too large.')
    return ole.openstream(name).read()


def text(ole, prop):
    for kind, encoding in (('001F', 'utf-16-le'), ('001E', 'cp1252')):
        data = stream(ole, f'__substg1.0_{prop}{kind}')
        if data is not None:
            return data.decode(encoding, errors='replace').rstrip('\x00').strip()
    return ''


def sent_time(ole):
    """Submit time for sent mail, delivery time for received mail; FILETIME values in the property stream."""
    data = stream(ole, '__properties_version1.0') or b''
    found = {}
    # The top-level message's property stream has a 32-byte header, then 16-byte entries.
    for offset in range(32, len(data) - 15, 16):
        tag, _, value = struct.unpack_from('<IIQ', data, offset)
        if tag & 0xFFFF == 0x0040 and tag >> 16 in (SUBMITTED, DELIVERED) and value:
            found[tag >> 16] = datetime(1601, 1, 1, tzinfo=timezone.utc) + timedelta(microseconds=value // 10)
    return found.get(SUBMITTED) or found.get(DELIVERED)


def read_msg(ole):
    """Return sender, subject, body, occurred_at and message_id, or raise ValueError."""
    headers = Parser(policy=policy.default).parsestr(text(ole, HEADERS), headersonly=True) if text(ole, HEADERS) else None
    occurred = None
    if headers is not None and headers.get('Date'):
        try:
            occurred = parsedate_to_datetime(str(headers['Date']))
        except (TypeError, ValueError):
            occurred = None
    occurred = occurred if occurred and occurred.tzinfo else sent_time(ole)
    sender = parseaddr(str(headers['From']))[1] if headers is not None and headers.get('From') else ''
    for prop in (SENDER_SMTP, SENDER_EMAIL, SENT_AS_EMAIL):
        if sender:
            break
        value = text(ole, prop)
        # Internal Exchange senders can be stored as an X.500 path rather than an address.
        sender = value if '@' in value else ''
    body = text(ole, BODY)
    html = None
    if not body:
        data = stream(ole, f'__substg1.0_{HTML}0102')
        html = data.decode('utf-8', errors='replace') if data else None
    message_id = text(ole, MESSAGE_ID) or (str(headers.get('Message-ID', '')) if headers is not None else '')
    from .email_files import msg_files
    def text_at(path):
        for kind, encoding in (('001F', 'utf-16-le'), ('001E', 'cp1252')):
            data = stream(ole, path + kind)
            if data is not None:
                return data.decode(encoding, errors='replace').rstrip('\x00').strip()
        return ''
    files = msg_files(ole, lambda path: stream(ole, path), text_at)
    # Recipients: the transport headers when present, otherwise each recipient's SMTP address and display name.
    to_headers = (headers.get_all('To', []) + headers.get_all('Cc', [])) if headers is not None else []
    if not to_headers and hasattr(ole, 'listdir'):
        for entry in sorted({e[0] for e in ole.listdir() if e and e[0].startswith('__recip_version1.0_')})[:50]:
            address = next((v for v in (text_at(entry + '/__substg1.0_39FE'), text_at(entry + '/__substg1.0_3003')) if '@' in v), '')
            if address:
                name = text_at(entry + '/__substg1.0_3001').replace('"', '')
                to_headers.append(f'"{name}" <{address}>' if name and name != address else address)
    return {'to_headers': to_headers, 'sender': sender, 'subject': text(ole, SUBJECT), 'body': body, 'html': html, 'occurred_at': occurred, 'message_id': message_id.strip(), 'files': files}


def parse_msg_bytes(raw):
    import olefile
    if not olefile.isOleFile(io.BytesIO(raw)):
        raise ValueError('Not an Outlook message.')
    with olefile.OleFileIO(io.BytesIO(raw)) as ole:
        if len(ole.listdir()) > 2000:
            raise ValueError('Too many message parts.')
        return read_msg(ole)
