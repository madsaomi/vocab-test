from importlib import import_module

from django.db import migrations

_PUBLISH = import_module("apps.accounts.migrations.0011_dictionary_publish").Migration.operations[0].sql
_COMMIT = _PUBLISH[_PUBLISH.index("create or replace function public.commit_vocabulary"):]
_COMMIT = _COMMIT[:_COMMIT.index("end $$;") + len("end $$;")]
_STUDY = import_module("apps.accounts.migrations.0016_group_prompt_language")._STUDY_V2

# Lessons run in Russian and Karakalpak, so Uzbek is optional and an empty prompt is not stored.
COMMIT = _COMMIT.replace(
    "\n                 or nullif(btrim(prompts#>>'{uz,prompt}'),'') is null", ""
).replace(
    "'Заполните все три перевода.'", "'Заполните русский и каракалпакский переводы.'"
).replace(
    "from jsonb_each(prompts) where key in ('uz','kaa');",
    "from jsonb_each(prompts) where key in ('uz','kaa') and nullif(btrim(value->>'prompt'),'') is not null;",
)
# The study card shows the transcription from the v2 dictionary.
STUDY = _STUDY.replace(
    "          'audio', v.content->>'audio'\n",
    "          'audio', v.content->>'audio',\n          'ipa', v.content->>'ipa'\n",
)
assert COMMIT.count("uz,prompt") == 0 and "is not null;" in COMMIT and "'ipa'" in STUDY


class Migration(migrations.Migration):
    dependencies = [("student_port", "0018_retry_silent_recording")]
    operations = [
        migrations.RunSQL(COMMIT, reverse_sql=_COMMIT),
        migrations.RunSQL(STUDY, reverse_sql=_STUDY),
    ]
