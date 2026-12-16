-- A recording without speech (no_speech) also leaves the question open for another try (SPEC section 6).
-- Changes one line of the function in place; its owner and grants stay as they are.
do $migration$
declare
  definition text := pg_get_functiondef((
    select p.oid from pg_proc p
    where p.pronamespace = 'public'::regnamespace and p.proname = 'record_pronunciation_attempt'
  ));
  unsure_line constant text := $line$record_pronunciation_attempt.reason is distinct from 'low_confidence');$line$;
  silent_line constant text := $line$coalesce(record_pronunciation_attempt.reason, '') not in ('low_confidence', 'no_speech'));$line$;
begin
  if position(unsure_line in definition) = 0 then
    raise exception 'record_pronunciation_attempt has an unexpected definition';
  end if;
  execute replace(definition, unsure_line, silent_line);
end
$migration$;
