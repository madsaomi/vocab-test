-- An unsure recognition (low_confidence) leaves the question open for another try (SPEC section 6).
-- Changes one line of the function in place; its owner and grants stay as they are.
do $migration$
declare
  definition text := pg_get_functiondef((
    select p.oid from pg_proc p
    where p.pronamespace = 'public'::regnamespace and p.proname = 'record_pronunciation_attempt'
  ));
  final_line constant text := $line$record_pronunciation_attempt.status in ('correct', 'unavailable') or next_attempt >= 4;$line$;
  retry_line constant text := $line$record_pronunciation_attempt.status = 'correct' or next_attempt >= 4
    or (record_pronunciation_attempt.status = 'unavailable'
      and record_pronunciation_attempt.reason is distinct from 'low_confidence');$line$;
begin
  if position(final_line in definition) = 0 then
    raise exception 'record_pronunciation_attempt has an unexpected definition';
  end if;
  execute replace(definition, final_line, retry_line);
end
$migration$;
