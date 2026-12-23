"""Structural guards for the GitHub issue forms.

GitHub only displays a form's `name` in the template chooser, requires that
name to be unique and longer than three characters, and silently ignores a
`labels:` entry that does not exist in the repository. The label palette is
declared in `.github/workflows/labels-bootstrap.yml`; this suite keeps the
forms and the palette in sync and checks the shipped templates themselves.

These checks live in a pytest module rather than `tools/check_docs.py` because
`check_docs.py` must stay stdlib-only (it is started under `python -S` by
`test_docs_gate_starts_without_site_packages`), while PyYAML is a dev
dependency already used by the workflow guards.
"""

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
TEMPLATE_DIR = Path(".github") / "ISSUE_TEMPLATE"
LABELS_BOOTSTRAP = Path(".github") / "workflows" / "labels-bootstrap.yml"
LABEL_ENSURE_RE = re.compile(r'^\s*ensure\s+"([^"]+)"\s+"[0-9A-Fa-f]{6}"', re.MULTILINE)

VALID_IDEA = {
    "name": "Idea",
    "description": "Propose an idea or improvement",
    "labels": ["enhancement"],
    "body": [{"type": "markdown", "attributes": {"value": "hi"}}],
}


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def issue_template_problems(root: Path) -> list[str]:
    template_dir = root / TEMPLATE_DIR
    bootstrap = root / LABELS_BOOTSTRAP
    if not template_dir.is_dir():
        return [f"{TEMPLATE_DIR.as_posix()}: missing"]
    if not bootstrap.is_file():
        return [f"{LABELS_BOOTSTRAP.as_posix()}: missing"]
    declared = set(LABEL_ENSURE_RE.findall(bootstrap.read_text(encoding="utf-8")))
    problems: list[str] = []
    names: dict[str, str] = {}
    for path in sorted(template_dir.glob("*.yml")):
        rel = path.relative_to(root).as_posix()
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
        except yaml.YAMLError as exc:
            problems.append(f"{rel}: invalid YAML: {exc}")
            continue
        if not isinstance(data, dict):
            problems.append(f"{rel}: must be a YAML mapping")
            continue
        if path.name == "config.yml":
            continue
        name = data.get("name")
        if not isinstance(name, str) or len(name.strip()) <= 3:
            problems.append(f"{rel}: name must be a string longer than 3 characters")
        else:
            name = name.strip()
            if name in names:
                problems.append(
                    f"{rel}: duplicate template name {name!r} (also in {names[name]})"
                )
            else:
                names[name] = rel
        description = data.get("description")
        if not isinstance(description, str) or not description.strip():
            problems.append(f"{rel}: description is required")
        body = data.get("body")
        if not isinstance(body, list) or not body:
            problems.append(f"{rel}: body must be a non-empty list")
        labels = data.get("labels", [])
        if isinstance(labels, str):
            labels = [part.strip() for part in labels.split(",")]
        if not isinstance(labels, list):
            problems.append(f"{rel}: labels must be a list or comma-delimited string")
            continue
        for label in labels:
            if not isinstance(label, str):
                problems.append(f"{rel}: labels must be strings")
            elif label not in declared:
                problems.append(
                    f"{rel}: label {label!r} is not declared in "
                    f"{LABELS_BOOTSTRAP.as_posix()}"
                )
    return problems


def _template_tree(tmp_path, forms, labels=("bug", "enhancement")):
    palette = "".join(
        f'          ensure "{label}" "A2EEEF" "desc"\n' for label in labels
    )
    _write(
        tmp_path / LABELS_BOOTSTRAP,
        "jobs:\n  create-labels:\n    steps:\n      - run: |\n" + palette,
    )
    for filename, data in forms.items():
        _write(tmp_path / TEMPLATE_DIR / filename, yaml.safe_dump(data))
    return tmp_path


def test_shipped_issue_templates_match_the_label_palette():
    assert issue_template_problems(ROOT) == []


def test_issue_templates_accept_a_valid_form(tmp_path):
    root = _template_tree(
        tmp_path,
        {
            "idea.yml": VALID_IDEA,
            "config.yml": {"blank_issues_enabled": False},
        },
    )

    assert issue_template_problems(root) == []


def test_issue_templates_accept_comma_delimited_labels(tmp_path):
    form = {**VALID_IDEA, "labels": "bug, enhancement"}
    root = _template_tree(tmp_path, {"idea.yml": form})

    assert issue_template_problems(root) == []


def test_issue_templates_accept_a_quoted_name_with_escapes(tmp_path):
    root = _template_tree(tmp_path, {})
    _write(
        root / TEMPLATE_DIR / "idea.yml",
        'name: "\\u0049dea"\n'
        "description: Propose an idea\n"
        'labels: ["enhancement"]\n'
        "body:\n"
        "  - type: markdown\n"
        "    attributes:\n"
        "      value: hi\n",
    )

    assert issue_template_problems(root) == []


def test_issue_templates_flag_duplicate_names(tmp_path):
    root = _template_tree(
        tmp_path,
        {
            "idea.yml": VALID_IDEA,
            "second.yml": VALID_IDEA,
        },
    )

    problems = issue_template_problems(root)

    assert any("duplicate template name 'Idea'" in problem for problem in problems), problems
    assert any("second.yml" in problem for problem in problems), problems


def test_issue_templates_flag_a_name_of_three_characters_or_less(tmp_path):
    root = _template_tree(tmp_path, {"idea.yml": {**VALID_IDEA, "name": "Bug"}})

    problems = issue_template_problems(root)

    assert any("longer than 3 characters" in problem for problem in problems), problems


def test_issue_templates_flag_a_missing_name(tmp_path):
    form = {key: value for key, value in VALID_IDEA.items() if key != "name"}
    root = _template_tree(tmp_path, {"idea.yml": form})

    problems = issue_template_problems(root)

    assert any("longer than 3 characters" in problem for problem in problems), problems


def test_issue_templates_flag_missing_description_and_body(tmp_path):
    root = _template_tree(
        tmp_path,
        {"idea.yml": {"name": "Idea", "labels": ["enhancement"]}},
    )

    problems = issue_template_problems(root)

    assert any("description is required" in problem for problem in problems), problems
    assert any("body must be a non-empty list" in problem for problem in problems), problems


def test_issue_templates_flag_a_non_list_body(tmp_path):
    root = _template_tree(
        tmp_path,
        {"idea.yml": {**VALID_IDEA, "body": {"type": "markdown"}}},
    )

    problems = issue_template_problems(root)

    assert any("body must be a non-empty list" in problem for problem in problems), problems


def test_issue_templates_flag_an_undeclared_label(tmp_path):
    root = _template_tree(
        tmp_path,
        {"idea.yml": {**VALID_IDEA, "labels": ["enhancement", "idea"]}},
    )

    problems = issue_template_problems(root)

    assert any("label 'idea' is not declared" in problem for problem in problems), problems


def test_issue_templates_flag_an_undeclared_comma_delimited_label(tmp_path):
    root = _template_tree(
        tmp_path,
        {"idea.yml": {**VALID_IDEA, "labels": "bug, idea"}},
    )

    problems = issue_template_problems(root)

    assert any("label 'idea' is not declared" in problem for problem in problems), problems


def test_issue_templates_flag_invalid_yaml(tmp_path):
    root = _template_tree(tmp_path, {})
    _write(root / TEMPLATE_DIR / "idea.yml", "name: [unclosed\n")

    problems = issue_template_problems(root)

    assert any("invalid YAML" in problem for problem in problems), problems


def test_issue_templates_flag_a_missing_directory(tmp_path):
    problems = issue_template_problems(tmp_path)

    assert any(".github/ISSUE_TEMPLATE: missing" in problem for problem in problems), problems
