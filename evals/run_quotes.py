"""
Measure the quote checker on quotations altered in known ways. No AI needed.

    python evals/run_quotes.py

Sources are public-domain texts. Alterations are generated, so this measures
whether small changes are caught, not how people misquote in the wild.
"""
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agent.tools.quotes import check_quote  # noqa: E402

SOURCE = """Four score and seven years ago our fathers brought forth on this continent, a new nation, conceived in Liberty, and dedicated to the proposition that all men are created equal.
Now we are engaged in a great civil war, testing whether that nation, or any nation so conceived and so dedicated, can long endure.
We are met on a great battle-field of that war.
We have come to dedicate a portion of that field, as a final resting place for those who here gave their lives that that nation might live.
The world will little note, nor long remember what we say here, but it can never forget what they did here.
Congress shall make no law respecting an establishment of religion, or prohibiting the free exercise thereof; or abridging the freedom of speech, or of the press.
No Soldier shall, in time of peace be quartered in any house, without the consent of the Owner, nor in time of war, but in a manner to be prescribed by law.
Excessive bail shall not be required, nor excessive fines imposed, nor cruel and unusual punishments inflicted.
The powers not delegated to the United States by the Constitution, nor prohibited by it to the States, are reserved to the States respectively, or to the people.
In Suits at common law, where the value in controversy shall exceed twenty dollars, the right of trial by jury shall be preserved.
Neither slavery nor involuntary servitude, except as a punishment for crime whereof the party shall have been duly convicted, shall exist within the United States.
The Senate of the United States shall be composed of two Senators from each State, elected by the people thereof, for six years; and each Senator shall have one vote."""
INVENTED = [
    "The people are the only true guardians of a republic that hopes to survive its founders",
    "A nation that forgets its fallen soldiers will soon forget the reasons it was built",
    "No citizen shall be compelled to pay a tax without a vote in the town meeting",
    "Every State may set its own rules for the election of judges and sheriffs",
    "Liberty is purchased daily by those who are willing to stand guard over it",
    "The press shall answer to no minister and no court for what it prints in good faith",
]


def main() -> None:
    lines = SOURCE.split("\n")
    cases = []
    for line in lines:
        words = line.split()
        cases.append(("word for word", line, "EXACT"))
        cases.append(("curly quotes, case, spacing", "\u201c" + "  ".join(line.upper().split()) + "\u201d", "EXACT"))
        cases.append(("marked omission", " ".join(words[:5]) + " ... " + " ".join(words[-5:]), "EXACT"))
        mid = len(words) // 2
        cases.append(("one word replaced", " ".join(words[:mid] + ["certainly"] + words[mid + 1:]), "ALTERED"))
        cases.append(("one word dropped, unmarked", " ".join(words[:mid] + words[mid + 1:]), "ALTERED"))
        flipped = re.sub(r"\bshall not\b", "shall", line)
        flipped = flipped if flipped != line else re.sub(r"\b(shall|will|are|can|have)\b", r"\1 not", line, count=1)
        if flipped != line:
            cases.append(("meaning reversed with not", flipped, "ALTERED"))
    cases += [("invented quote", q, "NOT_FOUND") for q in INVENTED]
    table = defaultdict(lambda: [0, 0])
    missed = 0
    for kind, quote, want in cases:
        got = check_quote(quote, SOURCE)["status"]
        table[kind][0] += got == want
        table[kind][1] += 1
        missed += want != "EXACT" and got == "EXACT"
    print(json.dumps({
        "cases": len(cases), "correct": sum(v[0] for v in table.values()),
        "bad_quotes_passed_as_exact": missed,
        "by_type": {k: f"{a}/{b}" for k, (a, b) in table.items()},
    }, indent=1))


if __name__ == "__main__":
    main()
