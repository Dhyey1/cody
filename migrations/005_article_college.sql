-- A help article written from one college's ticket or question stays in that college. NULL = the platform's own help,
-- shown to every college (the seeded articles).
ALTER TABLE faq ADD COLUMN IF NOT EXISTS college_id INTEGER REFERENCES colleges(id);
ALTER TABLE faq ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant ON faq USING (app_tenant() IS NULL OR college_id IS NULL OR college_id = app_tenant())
  WITH CHECK (app_tenant() IS NULL OR college_id = app_tenant());
