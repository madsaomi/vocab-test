"""Words the recognizer cannot tell apart: they sound the same, so any spelling is the expected word."""

# shortcut: a fixed list of common school words, extend it when a new dictionary brings other pairs.
HOMOPHONE_GROUPS = tuple(tuple(line.split()) for line in """
ate eight
be bee b
bear bare
blew blue
board bored
brake break
buy by bye
cell sell
cent scent sent
center centre
cereal serial
check cheque
chews choose
color colour
dear deer
die dye
eye i
fair fare
favorite favourite
feat feet
find fined
flea flee
flew flu
flour flower
for four
gray grey
great grate
groan grown
guessed guest
hair hare
heal heel
hear here
higher hire
him hymn
hole whole
hour our
key quay
knew new
knight night
knot not
know no
knows nose
loan lone
made maid
mail male
main mane
meat meet
meter metre
missed mist
morning mourning
neighbor neighbour
none nun
one won
pail pale
pain pane
pair pear
passed past
pause paws
peace piece
peak peek
plain plane
pray prey
principal principle
program programme
rain reign rein
read reed
right write
ring wring
road rode
role roll
sail sale
scene seen
sea see c
seam seem
sew so
side sighed
sight site cite
some sum
son sun
stair stare
stake steak
stationary stationery
steal steel
storey story
tail tale
tea tee t
theater theatre
their there they're
threw through
throne thrown
tide tied
tire tyre
to too two
toe tow
waist waste
wait weight
war wore
way weigh
weak week
wear where
weather whether
which witch
who's whose
wood would
worn warn
you're your
""".split("\n") if line)

_GROUP = {word: group for group in HOMOPHONE_GROUPS for word in group}


def sounds_like(heard, expected):
    if heard == expected or heard in _GROUP.get(expected, ()):
        return True
    # The past tense "read" sounds like "red". The reverse would accept "red" for "to read".
    return expected == "red" and heard == "read"
