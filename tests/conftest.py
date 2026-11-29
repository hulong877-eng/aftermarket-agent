import os

os.environ.setdefault("JWT_SECRET", "test-secret-0123456789-abcdefghijklmnop")
os.environ.setdefault("INTERNAL_TOKEN", "test-internal-token-0123456789-abcdef")
os.environ.setdefault("APP_MODE", "all")
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://app:app@localhost:5432/aftermarket")
os.environ.setdefault("PAYMENT_MOCK_SECRET", "test-payment-secret-0123456789")
