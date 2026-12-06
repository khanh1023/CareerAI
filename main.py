"""Entrypoint WSGI khi triển khai lên Vercel."""
from app import create_app

app = create_app()
