"""Feature permissions, two layers, both enforced in code (never by the model):

  college_features      which features a college subscribes to (one row per college x feature, enabled 0/1)
  user_feature_denies   features switched off for one user; a user gets everything their college has, minus these

On top of both, the role rules in tools.TOOLS still apply (a student never gets class_attendance).
A college gets a row for every feature it has none for yet (a new college, or a newly launched feature), switched on;
rows that exist, on or off, are never touched again."""

FEATURES = {  # key: (label, tools)
    "attendance": ("Attendance", ("my_attendance", "class_attendance", "attendance_stats")),
    "assignments": ("Assignments", ("my_assignments", "submissions", "create_assignment")),
    "results": ("Results", ("my_results",)),
    "timetable": ("Timetable", ("my_schedule",)),
    "notices": ("Notices", ("notices", "draft_notice")),
    "syllabus": ("Syllabus", ("syllabus_status", "syllabus_completion")),
    "feedback": ("Feedback", ("feedback_summary", "feedback_stats")),
    "events": ("Events", ("achievements_events",)),
    "help": ("Help articles", ("search_help",)),
    "support": ("Support", ("my_tickets", "raise_ticket")),
    "profile": ("Profile", ("my_profile",)),
    "knowledge": ("College documents", ("search_college_docs",)),
}
FEATURE_OF = {tool: f for f, (_, tools) in FEATURES.items() for tool in tools}


def backfill(conn):
    """Missing (college, feature) rows are added switched on; an existing row, on or off, is never changed."""
    conn.execute("INSERT OR IGNORE INTO college_features(college_id, feature, enabled) "
                 "SELECT c.id, f, 1 FROM colleges c CROSS JOIN unnest(?::text[]) AS f", (list(FEATURES),))


def college(conn, college_id) -> set:
    return {r[0] for r in conn.execute("SELECT feature FROM college_features WHERE college_id=? AND enabled=1", (college_id,))}


def denied(conn, user_id) -> set:
    return {r[0] for r in conn.execute("SELECT feature FROM user_feature_denies WHERE user_id=?", (user_id,))}


def allowed(conn, user) -> set:
    """Features this user may use right now (before role rules)."""
    return college(conn, user["college_id"]) - denied(conn, user["id"])


def lock(conn, user, tool) -> tuple[str, str] | None:
    """-> None if the tool's feature is open to this user, else (feature, "college" | "user")."""
    feature = FEATURE_OF.get(tool)
    if feature is None:
        return None
    if feature not in college(conn, user["college_id"]):
        return feature, "college"
    if feature in denied(conn, user["id"]):
        return feature, "user"
    return None


def set_college(conn, college_id, feature, enabled):
    conn.execute("INSERT INTO college_features(college_id, feature, enabled) VALUES (?,?,?) "
                 "ON CONFLICT(college_id, feature) DO UPDATE SET enabled=excluded.enabled", (college_id, feature, int(enabled)))


def set_user(conn, user_id, feature, enabled):
    if enabled:
        conn.execute("DELETE FROM user_feature_denies WHERE user_id=? AND feature=?", (user_id, feature))
    else:
        conn.execute("INSERT OR IGNORE INTO user_feature_denies(user_id, feature) VALUES (?,?)", (user_id, feature))
