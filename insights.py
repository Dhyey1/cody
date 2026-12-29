"""College admin: insights. Read-only usage, unanswered questions and support numbers for the admin's own college.
No feature lock: permissions.FEATURES has no analytics feature.
Unanswered questions: no user id or name; redacted, tags/links stripped, cut to 120 chars, and only questions asked
MIN_REPEAT+ times (a one-off may name a person). Thumbs are null under MIN_RATED ratings (one rating is one person).
tickets.scope="all_time": the status counts and over_sla are not windowed; median_first_response_min is."""
import statistics
import time
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException

import auth
import db
import safety

router = APIRouter(prefix="/api/insights")
MIN_REPEAT, MIN_RATED = 2, 3
SLA_HOURS = 24  # an unanswered ticket older than this is over SLA


def admin(user: auth.User) -> dict:
    if user["role"] != "admin":
        raise HTTPException(403, "forbidden")
    return user


Msgs = ("FROM ai_messages m JOIN ai_conversations cv ON cv.id=m.conversation_id JOIN users u ON u.id=cv.user_id "
        "WHERE u.college_id=? AND m.ts>=? AND m.ts<=?")


@router.get("")
def insights(user: Annotated[dict, Depends(admin)], days: int = 30):
    if days not in (7, 30, 90):
        raise HTTPException(422, "days must be 7, 30 or 90")
    cid, now = user["college_id"], time.time()
    today = datetime.fromtimestamp(now, timezone.utc).date()
    first = today - timedelta(days=days - 1)
    since = datetime(first.year, first.month, first.day, tzinfo=timezone.utc).timestamp()
    with db.session() as c:
        total, active = c.execute("SELECT COUNT(*), (SELECT COUNT(DISTINCT cv.user_id) " + Msgs + " AND m.role='user') "
                                  "FROM users WHERE college_id=?", (cid, since, now, cid)).fetchone()
        up, down, n = c.execute("SELECT COUNT(*) FILTER (WHERE m.rating=1), COUNT(*) FILTER (WHERE m.rating=-1), "
                                "COUNT(*) FILTER (WHERE m.role='user') "
                                + Msgs, (cid, since, now)).fetchone()
        per = dict(c.execute("SELECT to_char(to_timestamp(m.ts) AT TIME ZONE 'UTC', 'YYYY-MM-DD'), COUNT(*) " + Msgs + " AND m.role='user' GROUP BY 1", (cid, since, now)))
        tools = Counter(t for (s,) in c.execute("SELECT m.tools " + Msgs + " AND m.role='assistant' AND m.tools IS NOT NULL", (cid, since, now))
                        for t in s.split(",") if t)
        asked = {}  # normalized text -> [shown text, count, last_ts]
        for q, ts in c.execute("SELECT question, ts FROM ai_unanswered WHERE college_id=? AND ts>=? ORDER BY ts", (cid, since)):
            text = safety.clean_data(q, 120)
            if not text:  # all tags/links: nothing left to show
                continue
            e = asked.setdefault(text.lower(), [text, 0, 0])
            e[1] += 1
            e[2] = ts
        t = c.execute("SELECT status, created_ts, first_response_ts FROM tickets WHERE college_id=? AND platform=0", (cid,)).fetchall()
    waits = list(r["first_response_ts"] - r["created_ts"] for r in t if r["first_response_ts"] and r["created_ts"] >= since)
    return {
        "days": days, "users": {"total": total, "active": active},
        "messages": {"total": n, "thumbs_up": up if up + down >= MIN_RATED else None,
                     "thumbs_down": down if up + down >= MIN_RATED else None},
        "per_day": [{"date": (d := (first + timedelta(days=i)).isoformat()), "messages": per.get(d, 0)} for i in range(days)],
        "top_tools": [{"tool": k, "count": v} for k, v in tools.most_common(10)],
        "unanswered": [{"text": e[0], "count": e[1], "last_ts": e[2]} for e in sorted(asked.values(), key=lambda e: -e[2]) if e[1] >= MIN_REPEAT][:20],
        "tickets": {"scope": "all_time", "open": sum(r["status"] == "open" for r in t), "waiting_on_user": sum(r["status"] == "waiting_on_user" for r in t),
                    "resolved": sum(r["status"] == "resolved" for r in t),
                    "median_first_response_min": round(statistics.median(waits) / 60, 1) if waits else None,
                    "over_sla": sum(r["status"] == "open" and not r["first_response_ts"] and now - r["created_ts"] > SLA_HOURS * 3600 for r in t)},
    }
