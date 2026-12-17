#!/usr/bin/env python3
"""Generate "ExFactor Ontology release notes.txt" deterministically (refs #2826).

Every dynamic section is derived from artifacts of one single build:

  - added / modified classes: the Bubastis diff between the previously
    *published* efo.owl and this release's build/efo.owl;
  - obsoleted classes: the delta of the owl:deprecated report (obsoletes.tsv)
    between the previous release and this build — never IRI set-difference,
    so a live class can no longer be reported as deleted;
  - header counts and class count: counted from those same inputs.

The notes report a single obsoleted list: newly deprecated classes (with
their replacements) together with classes genuinely absent from the build
(e.g. merged away upstream), which appear as further obsoleted entries. For
the latter, the replacement is looked up in the upstream obsoletes table
(the obsoletes query run over the pinned MONDO mirror), since EFO itself no
longer records anything about them; a gone class from that upstream namespace
which upstream does not deprecate is an error (it is live upstream and merely
dropped out of the import). Classes absent from the previous release
that return to the build already deprecated (e.g. restored obsolete MONDO
seeds) are likewise listed as obsoleted, not as new classes.

The script refuses to write notes whose inputs contradict each other (e.g. a
"deleted" class that the obsoletes report still sees, which would mean the
diff and the reports were produced from different snapshots).
"""

import argparse
import datetime
import re
import sys


def fail(msg):
    sys.exit("generate_release_notes: ERROR: %s" % msg)


def strip_term(value):
    """Normalize a SPARQL TSV term: <iri> or "literal" -> bare string."""
    value = value.strip()
    if value.startswith("<") and value.endswith(">"):
        return value[1:-1]
    if value.startswith('"') and value.endswith('"'):
        return value[1:-1]
    return value


def read_obsoletes(path):
    """Read an obsoletes.tsv (cls / replCls / consCls) into {iri: (repl, consider)}."""
    result = {}
    with open(path, encoding="utf-8") as f:
        for i, line in enumerate(f):
            if i == 0 and line.startswith("?"):
                continue
            cells = line.rstrip("\n").split("\t")
            if not cells or not cells[0].strip():
                continue
            cls = strip_term(cells[0])
            repl = strip_term(cells[1]) if len(cells) > 1 and cells[1].strip() else ""
            cons = strip_term(cells[2]) if len(cells) > 2 and cells[2].strip() else ""
            if cls not in result or (repl, cons) > result[cls]:
                result[cls] = (repl, cons)
    return result


def read_labels(path):
    labels = {}
    with open(path, encoding="utf-8") as f:
        for i, line in enumerate(f):
            if i == 0 and line.startswith("?"):
                continue
            cells = line.rstrip("\n").split("\t")
            if len(cells) < 2 or not cells[0].strip():
                continue
            cls = strip_term(cells[0])
            label = strip_term(cells[1])
            labels.setdefault(cls, []).append(label)
    return labels


def read_class_count(path):
    total = 0
    with open(path, encoding="utf-8") as f:
        for i, line in enumerate(f):
            if i == 0 and line.startswith("?"):
                continue
            cells = line.rstrip("\n").split("\t")
            if len(cells) < 2 or not cells[1].strip():
                continue
            total += int(strip_term(cells[1]))
    return total


def parse_bubastis(path):
    """Split a Bubastis diff into its @-marked sections.

    Returns {marker: (verbatim_block_text, [class_iris])} plus the summary
    counts Bubastis printed, for cross-checking.
    """
    text = open(path, encoding="utf-8").read()
    chunks = re.split(r"^#{4,}\s*$", text, flags=re.M)
    summary, sections = chunks[0], chunks[1:]

    counts = {}
    for kind in ("changed", "added", "deleted"):
        m = re.search(r"^Number of classes %s: (\d+)" % kind, summary, re.M)
        if not m:
            fail("Bubastis summary lacks a 'Number of classes %s' line" % kind)
        counts[kind] = int(m.group(1))

    parsed = {}
    for chunk in sections:
        chunk = chunk.strip("\n")
        if not chunk:
            continue
        lines = chunk.split("\n")
        marker = lines[0].strip()
        if not marker.startswith("@"):
            fail("Bubastis section does not start with an @ marker: %r" % marker)
        body = "\n".join(lines[1:]).strip("\n")
        iris = re.findall(r"^Class: (\S+)", body, re.M)
        parsed[marker] = (body, iris)
    return parsed, counts


def format_obsoleted(entries):
    """entries: {iri: (label, repl, consider)} -> one flat obsoleted list."""
    blocks = []
    for iri in sorted(entries):
        label, repl, cons = entries[iri]
        block = "Class: %s\nLabel(s): %s" % (iri, label)
        if repl:
            block += "\nReplaced by: %s" % repl
        elif cons:
            block += "\nConsider: %s" % cons
        else:
            block += "\nReplaced by: none"
        blocks.append(block)
    return "\n\n".join(blocks) if blocks else "None."


def deleted_labels(body):
    """Map Class IRI -> label for the blocks of Bubastis's deleted section."""
    result = {}
    current = None
    for line in body.split("\n"):
        m = re.match(r"^Class: (\S+)", line)
        if m:
            current = m.group(1)
            continue
        m = re.match(r"^Label\(s\): (.*?)\s*$", line)
        if m and current:
            result[current] = m.group(1)
            current = None
    return result


def drop_class_blocks(body, iris):
    """Remove the Bubastis blocks (from a "Class: <iri>" line up to the next
    one) whose class is in iris, keeping the other blocks verbatim."""
    blocks, current = [], []
    for line in body.split("\n"):
        if line.startswith("Class: ") and current:
            blocks.append(current)
            current = []
        current.append(line)
    if current:
        blocks.append(current)
    kept = []
    for block in blocks:
        m = re.match(r"^Class: (\S+)", block[0])
        if m and m.group(1) in iris:
            continue
        kept.append("\n".join(block))
    return "\n".join(kept).strip("\n")


def ordinal_date(dt):
    day = dt.day
    if 11 <= day % 100 <= 13:
        suffix = "th"
    else:
        suffix = {1: "st", 2: "nd", 3: "rd"}.get(day % 10, "th")
    return "%d%s %s %d" % (day, suffix, dt.strftime("%B"), dt.year)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--bubastis", required=True,
                    help="Bubastis diff: previous published efo.owl vs this build/efo.owl")
    ap.add_argument("--obsoletes", required=True,
                    help="reports/obsoletes.tsv regenerated from this build")
    ap.add_argument("--previous-obsoletes", required=True,
                    help="obsoletes.tsv computed from the previous published efo.owl")
    ap.add_argument("--upstream-obsoletes", default=None,
                    help="obsoletes.tsv computed from an upstream mirror (e.g. the "
                         "pinned mondo-base); used to find replacements for classes "
                         "that are gone from this build")
    ap.add_argument("--labels", required=True,
                    help="class-labels TSV computed from this build")
    ap.add_argument("--class-counts", required=True,
                    help="reports/class-count-by-prefix.tsv regenerated from this build")
    ap.add_argument("--template", required=True)
    ap.add_argument("--version", required=True)
    ap.add_argument("--date", default=None,
                    help='e.g. "15th September 2026"; defaults to today')
    ap.add_argument("-o", "--output", required=True)
    args = ap.parse_args()

    sections, bub_counts = parse_bubastis(args.bubastis)

    def section(marker):
        if marker not in sections:
            return ("None.", [])
        return sections[marker]

    new_body, new_iris = section("@Classes new to this version")
    mod_body, mod_iris = section("@Classes modified from previous")
    del_body, del_iris = section("@Classes deleted from this version")

    for kind, found in (("added", new_iris), ("changed", mod_iris), ("deleted", del_iris)):
        if bub_counts[kind] != len(found):
            fail("Bubastis says %d classes %s but its diff lists %d"
                 % (bub_counts[kind], kind, len(found)))

    cur_obs = read_obsoletes(args.obsoletes)
    prev_obs = read_obsoletes(args.previous_obsoletes)
    labels = read_labels(args.labels)
    newly = {iri: cur_obs[iri] for iri in cur_obs if iri not in prev_obs}

    # Consistency gates: all inputs must describe the same build.
    live_missing = [iri for iri in new_iris if iri not in labels]
    if live_missing:
        fail("classes reported new are not declared in this build (snapshot mismatch?): %s"
             % ", ".join(live_missing[:5]))
    obsolete_but_deleted = [iri for iri in del_iris if iri in cur_obs]
    if obsolete_but_deleted:
        fail("classes reported deleted are still present as obsoleted classes in "
             "obsoletes.tsv — the diff and the reports disagree: %s"
             % ", ".join(obsolete_but_deleted[:5]))
    # A class absent from the previous release that enters this build already
    # deprecated (e.g. an obsolete upstream seed restored after an earlier
    # release dropped it) is not a new class: report it as obsoleted, with its
    # replacement, and leave it out of the new-class list and count.
    obsolete_and_new = sorted(iri for iri in newly if iri in new_iris)
    for iri in obsolete_and_new:
        print("generate_release_notes: NOTE: %s returns to the build already obsoleted; "
              "listed as obsoleted, not new" % iri, file=sys.stderr)
    if obsolete_and_new:
        new_body = drop_class_blocks(new_body, set(obsolete_and_new))
    n_added = len(new_iris) - len(obsolete_and_new)

    # One flat obsoleted list: newly deprecated classes, plus classes gone
    # from the build entirely (e.g. merged away upstream), labelled from the
    # Bubastis diff since they no longer exist in this build.
    obsoleted = {}
    for iri in newly:
        repl, cons = newly[iri]
        label_list = labels.get(iri)
        if label_list:
            label = ", ".join(sorted(label_list))
        else:
            label = "(no label)"
            print("generate_release_notes: WARNING: no label found for obsoleted class %s" % iri,
                  file=sys.stderr)
        obsoleted[iri] = (label, repl, cons)
    removed_labels = deleted_labels(del_body)
    upstream = read_obsoletes(args.upstream_obsoletes) if args.upstream_obsoletes else {}
    # A class gone from the build is only reported as obsoleted if its
    # ontology agrees. For a namespace the upstream table covers (e.g. MONDO_),
    # a gone class missing from that table is live upstream: it dropped out of
    # the import (typically an unseeded BOT ancestor no longer needed), so it
    # must be seeded rather than announced as obsolete.
    upstream_ns = {iri.rsplit("_", 1)[0] + "_" for iri in upstream if "_" in iri}
    live_upstream = sorted(iri for iri in del_iris
                           if iri not in upstream
                           and "_" in iri and iri.rsplit("_", 1)[0] + "_" in upstream_ns)
    if live_upstream:
        fail("classes gone from this build are not obsolete upstream (seed them in "
             "iri_dependencies/ to keep them, or they would be misreported as "
             "obsoleted): %s" % ", ".join(live_upstream))
    for iri in del_iris:
        repl, cons = upstream.get(iri, ("", ""))
        obsoleted[iri] = (removed_labels.get(iri, "(no label)"), repl, cons)
        where = ("replacement %s found upstream" % repl) if repl else \
                ("consider %s found upstream" % cons) if cons else \
                "no replacement found upstream"
        print("generate_release_notes: NOTE: %s is gone from this build; "
              "listed as obsoleted, %s" % (iri, where), file=sys.stderr)

    date = args.date or ordinal_date(datetime.date.today())
    replacements = {
        "@@VERSION@@": args.version,
        "@@DATE@@": date,
        "@@CLASS_COUNT@@": format(read_class_count(args.class_counts), ","),
        "@@N_CHANGED@@": str(bub_counts["changed"]),
        "@@N_ADDED@@": str(n_added),
        "@@N_OBSOLETED@@": str(len(obsoleted)),
        "@@NEW_CLASSES@@": new_body or "None.",
        "@@MODIFIED_CLASSES@@": mod_body or "None.",
        "@@OBSOLETED_CLASSES@@": format_obsoleted(obsoleted),
    }

    notes = open(args.template, encoding="utf-8").read()
    for token, value in replacements.items():
        if token not in notes:
            fail("template is missing token %s" % token)
        notes = notes.replace(token, value)
    leftover = re.findall(r"@@[A-Z_]+@@", notes)
    if leftover:
        fail("unreplaced tokens remain: %s" % ", ".join(sorted(set(leftover))))

    with open(args.output, "w", encoding="utf-8") as f:
        f.write(notes)
    print("generate_release_notes: wrote %s (version %s: %d added, %d changed, "
          "%d obsoleted)"
          % (args.output, args.version, n_added, bub_counts["changed"],
             len(obsoleted)))


if __name__ == "__main__":
    main()
