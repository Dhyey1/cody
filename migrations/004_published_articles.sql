-- Articles the support team publishes answer the same question directly, without the model.
ALTER TABLE faq ADD COLUMN IF NOT EXISTS published BOOLEAN NOT NULL DEFAULT FALSE;
