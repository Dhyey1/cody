-- Row-level security: the database's own wall between colleges, behind the code's checks.
-- A request by a college user runs with app.college_id set (db.session, from the signed `cid` claim); every college-scoped
-- table then shows and accepts only that college's rows, whatever the SQL says. Staff, sign-in and background jobs run
-- with it unset and see everything. The app connects as campus_app, which is not the owner and not a superuser, so this
-- applies to it (owners and superusers bypass RLS).
CREATE FUNCTION app_tenant() RETURNS integer LANGUAGE sql STABLE AS
  $$ SELECT NULLIF(current_setting('app.college_id', true), '')::integer $$;

-- tables that carry college_id themselves
DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['classes','notices','events','tickets','kb_docs','reports','college_features','ai_unanswered','audit']
  LOOP
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('CREATE POLICY tenant ON %I USING (app_tenant() IS NULL OR college_id = app_tenant()) '
                   'WITH CHECK (app_tenant() IS NULL OR college_id = app_tenant())', t);
  END LOOP;
END $$;

-- tables scoped through a parent (the parent's own policy filters the subquery)
DO $$
DECLARE r record;
BEGIN
  FOR r IN SELECT * FROM (VALUES
      ('students', 'class_id', 'classes'), ('subjects', 'class_id', 'classes'), ('timetable', 'class_id', 'classes'),
      ('attendance', 'student_id', 'students'), ('results', 'student_id', 'students'),
      ('submissions', 'student_id', 'students'), ('parent_child', 'student_id', 'students'),
      ('syllabus', 'subject_id', 'subjects'), ('assignments', 'subject_id', 'subjects'), ('feedback', 'subject_id', 'subjects'),
      ('kb_chunks', 'doc_id', 'kb_docs'), ('ticket_messages', 'ticket_id', 'tickets')) AS v(tbl, col, parent)
  LOOP
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', r.tbl);
    EXECUTE format('CREATE POLICY tenant ON %I USING (app_tenant() IS NULL OR %I IN (SELECT id FROM %I)) '
                   'WITH CHECK (app_tenant() IS NULL OR %I IN (SELECT id FROM %I))', r.tbl, r.col, r.parent, r.col, r.parent);
  END LOOP;
END $$;

-- Not here, on purpose: users (sign-in looks people up before any college is known, and the grounding check must see
-- every college's names to catch a cross-college leak), and chats (ai_*: scoped to the user in code, no college column).
