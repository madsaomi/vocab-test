"""Snapshot metadata shared by the scheduled backup and the offline restore."""
import json
import shutil

# Reviewed baseline through student_port.0011, independent of each archive.
TABLES = """
auth.identities
auth.sessions
auth.users
private.app_secrets
private.login_attempts
private.rate_limit_counters
public.approved_spelling_variants
public.assignment_check_questions
public.assignment_checks
public.assignment_followup_questions
public.assignment_followup_rounds
public.assignment_items
public.assignments
public.audit_logs
public.auth_group
public.auth_group_permissions
public.auth_permission
public.delivery_attempts
public.django_content_type
public.django_migrations
public.django_session
public.enrollments
public.focus_events
public.focus_settings
public.group_calendar_anchors
public.group_pauses
public.groups
public.guardian_links
public.guardians
public.learner_word_state
public.manager_students
public.notification_settings
public.notifications
public.oral_check_items
public.oral_checks
public.profiles
public.pronunciation_results
public.rate_limit_settings
public.review_history
public.review_level_cefr
public.review_session_questions
public.review_sessions
public.review_settings
public.session_answer_events
public.student_port_account
public.student_port_account_groups
public.student_port_account_user_permissions
public.teacher_groups
public.user_roles
public.vocabulary_imports
public.word_senses
public.word_version_translations
public.word_versions
""".split()

MIGRATIONS = set("""
auth.0001_initial
auth.0002_alter_permission_name_max_length
auth.0003_alter_user_email_max_length
auth.0004_alter_user_username_opts
auth.0005_alter_user_last_login_null
auth.0006_require_contenttypes_0002
auth.0007_alter_validators_add_error_messages
auth.0008_alter_user_username_max_length
auth.0009_alter_user_last_name_max_length
auth.0010_alter_group_name_max_length
auth.0011_update_proxy_permissions
auth.0012_alter_user_first_name_max_length
contenttypes.0001_initial
contenttypes.0002_remove_content_type_name
sessions.0001_initial
student_port.0001_initial
student_port.0002_legacy_schema
student_port.0003_progress_overview
student_port.0004_claims_only
student_port.0005_login_attempts
student_port.0006_readable_parent_digest
student_port.0007_exact_pronunciation_counts
student_port.0008_student_login
student_port.0009_manage_students
student_port.0010_dictionary_languages
student_port.0011_dictionary_publish
""".split())

# Use fixed, qualified identifiers only. No SQL is taken from backup metadata.
_COUNTS = " UNION ALL ".join(
    f"SELECT '{table}' AS name, count(*) AS rows FROM {table}" for table in TABLES
)
SUMMARY_SQL = f"""
SELECT json_build_object(
    'counts', (SELECT json_object_agg(name, rows) FROM ({_COUNTS}) AS counts),
    'migrations', (SELECT json_agg(app || '.' || name ORDER BY app COLLATE "C", name COLLATE "C")
                   FROM public.django_migrations)
)
"""


def verify(source, restored):
    if set(restored["counts"]) != set(TABLES):
        raise ValueError("missing required table")
    if not MIGRATIONS.issubset(restored["migrations"]):
        raise ValueError("missing required migration")
    if source is not None and source != restored:
        raise ValueError("snapshot mismatch")


# gzip -c from stdin emits a basic ten-byte header. Add the optional RFC 1952
# comment before encryption, leaving gunzip | pg_restore usable as before.
MAX_COMMENT = 65536


def add_manifest(source, packed, output):
    comment = json.dumps(source, separators=(",", ":")).encode("ascii")
    header = packed.read(10)
    if len(comment) > MAX_COMMENT or header[:4] != b"\x1f\x8b\x08\x00":
        raise ValueError("invalid gzip header or oversized metadata")
    output.write(header[:3] + b"\x10" + header[4:] + comment + b"\0")
    shutil.copyfileobj(packed, output)


def read_manifest(packed, filename):
    header = packed.read(10)
    if header[:4] == b"\x1f\x8b\x08\x00" and "-v1." not in filename:
        return None
    if header[:4] != b"\x1f\x8b\x08\x10":
        raise ValueError("missing snapshot metadata")
    comment, end, _ = packed.read(MAX_COMMENT + 1).partition(b"\0")
    if not end:
        raise ValueError("truncated snapshot metadata")
    source = json.loads(comment)
    if not isinstance(source, dict):
        raise ValueError("invalid snapshot metadata")
    return source
