begin;
set session_replication_role=replica;
create temp table x as select id from assignments where student_id::text like '00000000%';
delete from assignment_check_questions where assignment_id in (select id from x); delete from assignment_checks where assignment_id in (select id from x);
delete from assignment_items where assignment_id in (select id from x); delete from assignments where id in (select id from x);
delete from review_history where student_id::text like '00000000%'; delete from learner_word_state where student_id::text like '00000000%'; delete from pronunciation_results where student_id::text like '00000000%';
delete from group_calendar_anchors where group_id::text like '1000000%';
update groups set starts_on='2026-12-15' where id::text like '1000000%';
commit;
