export const reviewFields = [
  { name: "session_limit", label: "Максимум слов за сессию", min: 1, max: 100 },
  { name: "short_minutes", label: "Первая ступень, минуты", min: 1, max: 1439 },
  { name: "day_two", label: "Вторая ступень, дни", min: 1, max: 365 },
  { name: "day_week", label: "Третья ступень, дни", min: 1, max: 365 },
  { name: "day_month", label: "Четвёртая ступень, дни", min: 1, max: 365 },
  { name: "day_extended", label: "Длительное повторение, дни", min: 1, max: 365 },
] as const;

export type ReviewSettings = Record<(typeof reviewFields)[number]["name"], number>;
