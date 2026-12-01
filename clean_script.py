
import json
import os
import re
import sys
from pathlib import Path

from podcast_policy import find_publication_mentions, load_publication_terms


ROOT = Path(__file__).resolve().parent
OUTPUT_DIR = ROOT / "output" / "episode"
SCRIPT_FILE = OUTPUT_DIR / "script.md"
NARRATION_FILE = OUTPUT_DIR / "narration.txt"
CONFIG_FILE = ROOT / "config.json"
STORY_FILE = ROOT / "output" / "selected_story.json"

MINIMUM_NARRATION_CHARACTERS = 13500


def main():
    if not SCRIPT_FILE.exists():
        raise FileNotFoundError(
            f"{SCRIPT_FILE} is missing. Generate the script first."
        )

    config = {}

    if CONFIG_FILE.exists():
        with CONFIG_FILE.open("r", encoding="utf-8") as file:
            config = json.load(file)

    target_narration = int(
        config.get("minimum_narration_characters", MINIMUM_NARRATION_CHARACTERS)
    )
    minimum_required = int(
        config.get("minimum_required_narration_characters") or target_narration
    )
    maximum_allowed = int(config.get("maximum_narration_characters", 50000))
    if not 5000 <= maximum_allowed <= 60000:
        raise ValueError("maximum_narration_characters must be between 5000 and 60000.")
    if not 5000 <= minimum_required <= maximum_allowed:
        raise ValueError(
            "minimum_required_narration_characters must be between 5000 and the workspace maximum."
        )
    if not minimum_required <= target_narration <= maximum_allowed:
        raise ValueError(
            "minimum_narration_characters must be a workspace target between the required floor and maximum."
        )

    script_text = SCRIPT_FILE.read_text(encoding="utf-8")

    begin_count = script_text.count("BEGIN_NARRATION")
    end_count = script_text.count("END_NARRATION")

    if begin_count == 0:
        raise RuntimeError("No narration sections were found.")

    if begin_count != end_count:
        raise RuntimeError(
            f"Narration markers do not match: {begin_count} BEGIN "
            f"markers and {end_count} END markers."
        )

    pattern = re.compile(
        r"BEGIN_NARRATION\s*(.*?)\s*END_NARRATION",
        re.DOTALL,
    )

    sections = pattern.findall(script_text)

    if len(sections) != begin_count:
        raise RuntimeError(
            "Some narration blocks could not be extracted."
        )

    sections = [section.strip() for section in sections]

    for number, section in enumerate(sections, start=1):
        if not section:
            raise RuntimeError(
                f"Narration section {number} is empty."
            )

    # Expand common organization and technical abbreviations before text-to-speech.
    # Apply the same transformation to each persisted section, not only to the
    # flattened narration file, so later editorial agents cannot restore stale text.
    expansions = {
        "U.S.A.": "United States of America",
        "U.S.": "United States",
        "U.K.": "United Kingdom",
        "U.N.": "United Nations",
        "E.U.": "European Union",
        "N.A.T.O.": "North Atlantic Treaty Organization",
        "F.B.I.": "Federal Bureau of Investigation",
        "C.I.A.": "Central Intelligence Agency",
        "N.B.A.": "National Basketball Association",
        "N.F.L.": "National Football League",
        "M.L.B.": "Major League Baseball",
        "N.H.L.": "National Hockey League",
        "F.I.F.A.": "FIFA",
        "U.E.F.A.": "UEFA",
        "O.L.Y.M.P.I.C.S.": "Olympic Games",
        "P.O.W.": "prisoner of war",
        "P.M.": "prime minister",
        "C.E.O.": "chief executive officer",
        "U.S.D.": "United States dollars",
    }

    total_expansions = 0
    cleaned_sections = []
    for section in sections:
        cleaned = section
        for abbreviation, full_form in sorted(
            expansions.items(), key=lambda item: len(item[0]), reverse=True
        ):
            cleaned, count = re.subn(
                r"(?<!\w)" + re.escape(abbreviation) + r"(?!\w)",
                full_form,
                cleaned,
                flags=re.IGNORECASE,
            )
            total_expansions += count
        # The model is instructed to spell unknown initials out. This fallback
        # keeps dotted pairs together without altering any other words.
        cleaned = re.sub(
            r"\b([A-Z])\.\s*([A-Z])\.",
            r"\1\2",
            cleaned,
        )
        cleaned_sections.append(cleaned)
    sections = cleaned_sections
    narration_text = "\n\n".join(sections).strip()

    if total_expansions:
        print(
            f"Expanded {total_expansions} known abbreviation(s) for narration.",
            flush=True,
        )

    story = {}
    if STORY_FILE.exists():
        with STORY_FILE.open("r", encoding="utf-8") as file:
            story = json.load(file)

    publication_terms = load_publication_terms(story=story, config=config)
    if find_publication_mentions(narration_text, publication_terms):
        raise RuntimeError(
            "Final narration contains an external publication or source-feed name. "
            "The episode has been stopped before audio generation or upload."
        )

    actual_length = len(narration_text)
    was_trimmed_to_plan_limit = False
    if actual_length > maximum_allowed:
        # Trim at a sentence/word boundary while preserving the section list
        # used by the generator checkpoint and downstream editorial agents.
        trimmed_sections = []
        remaining = maximum_allowed
        for section in sections:
            separator_size = 2 if trimmed_sections else 0
            available = remaining - separator_size
            if available <= 0:
                break
            if len(section) <= available:
                trimmed_sections.append(section)
                remaining -= separator_size + len(section)
                continue
            candidate = section[:available]
            sentence_end = candidate.rfind(". ")
            if sentence_end >= int(available * 0.75):
                candidate = candidate[:sentence_end + 1].rstrip()
            else:
                word_end = candidate.rfind(" ")
                if word_end <= 0:
                    raise RuntimeError("Could not safely fit narration within the plan character limit.")
                candidate = candidate[:word_end].rstrip()
            if not candidate:
                raise RuntimeError("Could not safely trim narration without creating an empty section.")
            trimmed_sections.append(candidate)
            break
        sections = trimmed_sections
        narration_text = "\n\n".join(sections).strip()
        actual_length = len(narration_text)
        was_trimmed_to_plan_limit = True
        print(f"Trimmed narration to the plan maximum of {maximum_allowed} characters.", flush=True)

    print(f"Sections found: {len(sections)}", flush=True)
    print(f"Narration characters: {actual_length}", flush=True)
    print(f"Minimum required: {minimum_required}", flush=True)
    print(f"Maximum allowed: {maximum_allowed}", flush=True)

    if actual_length < minimum_required and not was_trimmed_to_plan_limit:
        raise RuntimeError(
            f"Narration contains {actual_length} characters. "
            f"At least {minimum_required} are required."
        )

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    NARRATION_FILE.write_text(narration_text, encoding="utf-8")

    # Persist the exact cleaned sections back into the durable generator
    # checkpoint. Reviewer repairs then start from the text that TTS will use.
    progress_path = OUTPUT_DIR / "sections_progress.json"
    if progress_path.exists():
        try:
            progress = json.loads(progress_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            progress = {}
        if isinstance(progress, dict):
            if progress.get("headline") != story.get("title"):
                raise RuntimeError("Script checkpoint headline does not match the selected story.")
            progress["sections"] = sections
            progress["completed_sections"] = len(sections)
            progress["current_narration_characters"] = actual_length
            progress["minimum_required_characters"] = minimum_required
            progress["target_narration_characters"] = target_narration
            progress["maximum_narration_characters"] = maximum_allowed
            temporary = progress_path.with_suffix(".tmp")
            temporary.write_text(
                json.dumps(progress, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            temporary.replace(progress_path)

    # Keep script.md aligned with the normalized narration sections.
    script_parts = [
        "EPISODE_SCRIPT_METADATA:",
        f"Podcast category: {os.getenv('PODCAST_CATEGORY', 'General')}",
        f"Required minimum narration characters: {minimum_required}",
        f"Workspace narration target: {target_narration}",
        f"Maximum narration characters: {maximum_allowed}",
        f"Generated sections: {len(sections)}",
        "",
    ]
    for number, section in enumerate(sections, start=1):
        script_parts.extend([
            f"BEGIN_SECTION_{number}",
            "BEGIN_NARRATION",
            section,
            "END_NARRATION",
            f"END_SECTION_{number}",
            "",
        ])
    SCRIPT_FILE.write_text("\n".join(script_parts), encoding="utf-8")

    print("SCRIPT VALIDATION COMPLETE", flush=True)
    print(f"Narration file: {NARRATION_FILE}", flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(
            f"ERROR: {type(exc).__name__}: {exc}",
            file=sys.stderr,
            flush=True,
        )
        sys.exit(1)
