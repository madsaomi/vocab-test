-- Demo vocabulary for local development only: Beginner level, days 1-6, ten words a day.
-- Loaded by `manage.py load_seed --demo`. Content shape matches the XLSX import (SPEC §3).
with batch as (
  insert into public.vocabulary_imports (owner_id, file_hash, rows, committed_at, changed_count)
  values ('00000000-0000-4000-8000-000000000005', repeat('d', 64), '[]', now() - interval '30 days', 60)
  on conflict (owner_id, file_hash) do update set changed_count = excluded.changed_count
  returning id
), words(day, word, translation, pos, example) as (values
  (1, 'journey', 'путешествие', 'noun', 'The journey took three days.'),
  (1, 'island', 'остров', 'noun', 'They lived on a small island.'),
  (1, 'bridge', 'мост', 'noun', 'We walked across the bridge.'),
  (1, 'market', 'рынок', 'noun', 'She buys fruit at the market.'),
  (1, 'ticket', 'билет', 'noun', 'I lost my train ticket.'),
  (1, 'luggage', 'багаж', 'noun', 'Our luggage was too heavy.'),
  (1, 'arrive', 'прибывать', 'verb', 'We arrive at noon.'),
  (1, 'abroad', 'за границей', 'adverb', 'He studied abroad for a year.'),
  (1, 'crowded', 'переполненный', 'adjective', 'The bus was crowded.'),
  (1, 'map', 'карта', 'noun', 'Look at the map.'),
  (2, 'kitchen', 'кухня', 'noun', 'Dinner is ready in the kitchen.'),
  (2, 'window', 'окно', 'noun', 'Open the window, please.'),
  (2, 'blanket', 'одеяло', 'noun', 'The blanket is warm.'),
  (2, 'mirror', 'зеркало', 'noun', 'She looked in the mirror.'),
  (2, 'drawer', 'ящик', 'noun', 'The keys are in the drawer.'),
  (2, 'ceiling', 'потолок', 'noun', 'The ceiling is very high.'),
  (2, 'stairs', 'лестница', 'noun', 'He ran up the stairs.'),
  (2, 'neighbour', 'сосед', 'noun', 'Our neighbour has a dog.'),
  (2, 'quiet', 'тихий', 'adjective', 'The street is quiet at night.'),
  (2, 'borrow', 'одалживать', 'verb', 'Can I borrow your pen?'),
  (3, 'courage', 'смелость', 'noun', 'It takes courage to speak first.'),
  (3, 'honest', 'честный', 'adjective', 'Be honest with me.'),
  (3, 'patient', 'терпеливый', 'adjective', 'A good teacher is patient.'),
  (3, 'proud', 'гордый', 'adjective', 'Her parents are proud of her.'),
  (3, 'shy', 'застенчивый', 'adjective', 'He is shy with strangers.'),
  (3, 'curious', 'любопытный', 'adjective', 'Cats are curious animals.'),
  (3, 'generous', 'щедрый', 'adjective', 'Thank you for your generous gift.'),
  (3, 'lazy', 'ленивый', 'adjective', 'Do not be lazy today.'),
  (3, 'brave', 'храбрый', 'adjective', 'The brave girl saved the cat.'),
  (3, 'kindness', 'доброта', 'noun', 'Thank you for your kindness.'),
  (4, 'weather', 'погода', 'noun', 'The weather is cold today.'),
  (4, 'cloud', 'облако', 'noun', 'A dark cloud covered the sun.'),
  (4, 'thunder', 'гром', 'noun', 'We heard thunder in the night.'),
  (4, 'freeze', 'замерзать', 'verb', 'Water freezes at zero degrees.'),
  (4, 'shadow', 'тень', 'noun', 'The tree gives a long shadow.'),
  (4, 'season', 'время года', 'noun', 'Spring is my favourite season.'),
  (4, 'forest', 'лес', 'noun', 'We walked through the forest.'),
  (4, 'river', 'река', 'noun', 'The river is wide here.'),
  (4, 'valley', 'долина', 'noun', 'The village lies in a valley.'),
  (4, 'desert', 'пустыня', 'noun', 'It rarely rains in the desert.'),
  (5, 'answer', 'ответ', 'noun', 'I know the answer.'),
  (5, 'explain', 'объяснять', 'verb', 'Can you explain this rule?'),
  (5, 'remember', 'помнить', 'verb', 'I remember your name.'),
  (5, 'mistake', 'ошибка', 'noun', 'Everyone makes mistakes.'),
  (5, 'notebook', 'тетрадь', 'noun', 'Write it in your notebook.'),
  (5, 'library', 'библиотека', 'noun', 'The library opens at nine.'),
  (5, 'lesson', 'урок', 'noun', 'The lesson starts soon.'),
  (5, 'improve', 'улучшать', 'verb', 'Practice will improve your English.'),
  (5, 'knowledge', 'знание', 'noun', 'Knowledge is power.'),
  (5, 'question', 'вопрос', 'noun', 'May I ask a question?'),
  (6, 'healthy', 'здоровый', 'adjective', 'Vegetables are healthy.'),
  (6, 'breakfast', 'завтрак', 'noun', 'I have breakfast at seven.'),
  (6, 'bread', 'хлеб', 'noun', 'Fresh bread smells great.'),
  (6, 'hungry', 'голодный', 'adjective', 'I am very hungry.'),
  (6, 'recipe', 'рецепт', 'noun', 'This recipe is simple.'),
  (6, 'spoon', 'ложка', 'noun', 'Eat the soup with a spoon.'),
  (6, 'bitter', 'горький', 'adjective', 'The coffee is bitter.'),
  (6, 'salt', 'соль', 'noun', 'Pass me the salt, please.'),
  (6, 'boil', 'кипятить', 'verb', 'Boil the water first.'),
  (6, 'taste', 'вкус', 'noun', 'I like the taste of honey.')
), senses as (
  insert into public.word_senses (word_key, sense_key)
  select 'demo-' || word, 'primary' from words
  on conflict (word_key, sense_key) do nothing
  returning id, word_key
)
insert into public.word_versions (sense_id, version, import_id, content, created_at)
select s.id, 1, (select id from batch), jsonb_build_object(
    'level', 'Beginner', 'unit', 'Unit ' || w.day, 'day', w.day,
    'word', w.word, 'translation', w.translation, 'part_of_speech', w.pos,
    'definition', '', 'example_1', w.example, 'example_2', '',
    'alternative_answers', '[]'::jsonb, 'word_key', 'demo-' || w.word, 'sense_key', 'primary'),
  now() - interval '30 days'
from words w join senses s on s.word_key = 'demo-' || w.word;
