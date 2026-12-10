from .models import KnownSpelling

PASSING_VERDICTS = ("correct", "spelling")


def is_passing(correct, total):
    return total > 0 and 5 * correct >= 4 * total


def normalize(value):
    return value.strip(" ").lower()


def one_edit_apart(first, second):
    if len(first) > len(second):
        first, second = second, first
    if len(second) - len(first) > 1:
        return False
    if len(first) == len(second):
        return sum(a != b for a, b in zip(first, second)) == 1
    index = next((i for i, pair in enumerate(zip(first, second)) if pair[0] != pair[1]), len(first))
    return first[index:] == second[index + 1:]


def grade(item, submitted):
    submitted = normalize(submitted)
    if not submitted:
        return "incorrect", "no_answer"
    expected = normalize(item.expected)
    if submitted == expected:
        return "correct", "exact"
    if submitted in map(normalize, item.alternatives or ()):
        return "correct", "accepted_alternative"
    if (
        len(expected) >= 5
        and 4 <= len(submitted) <= 121
        and submitted in map(normalize, item.approved_spellings or ())
        and one_edit_apart(submitted, expected)
        and not KnownSpelling.objects.filter(pk=submitted).exists()
    ):
        return "spelling", "approved_one_edit"
    return "incorrect", "unrecognized_answer"
