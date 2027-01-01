"""Something to start from when the voice bot makes up a scene or a secret itself. Left alone it takes a penguin
with a chef's hat or an elephant every time (2027-01-01)."""
import random

IDEAS = """kangaroo, snail, hedgehog, giraffe, crab, owl, flamingo, sloth, hippo, bee, goldfish, camel, raccoon, parrot, turtle, squirrel,
robot, ghost, snowman, pirate, astronaut, knight, mermaid, dragon, wizard, grandma, baby, clown, farmer, detective,
banana, cactus, teapot, umbrella, lighthouse, submarine, hot-air balloon, bathtub, trumpet, accordion, toaster, igloo, windmill, bus, ladder,
cheese, watermelon, birthday cake, spaghetti, popcorn, lemon, carrot, kite, skis, hammock, volcano, desert, library, train station, rollercoaster"""


def ideas(count: int = 3) -> str:
    return ", ".join(random.sample([" ".join(one.split()) for one in IDEAS.split(",")], count))
