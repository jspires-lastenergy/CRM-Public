"""Create untracked development secrets; never replaces an existing .env."""
import secrets
from pathlib import Path

root = Path(__file__).resolve().parent.parent
env = root / '.env'
if env.exists():
    raise SystemExit('.env already exists; left unchanged.')
text = (root / '.env.example').read_text()
text = text.replace('DJANGO_SECRET_KEY=\n', 'DJANGO_SECRET_KEY=' + secrets.token_urlsafe(48) + '\n')
text = text.replace('POSTGRES_PASSWORD=\n', 'POSTGRES_PASSWORD=' + secrets.token_urlsafe(32) + '\n')
env.write_text(text, encoding='utf-8')
print('Created .env with random local secrets.')
