#!/usr/bin/env python3
"""Build efo-term-branches.csv: every term of the release with its branch.

Reads two query results over build/efo.owl, as CSV:
  LIVE      term,label,branch      (../sparql/term-branches.sparql)
  OBSOLETE  term,label,replacedBy  (../sparql/obsolete-replacements.sparql)

and writes term,label,branch,obsolete,replaced_by, one row per (term, branch),
sorted by term then branch, so that the file is the same on every run.

A live term keeps the branches the query gave it. An obsolete term takes the
branches of the live term that replaces it, following term-replaced-by through
other obsolete terms, and replaced_by names that live term (several, joined by
"|", in the rare case of more than one). An obsolete term with no replacement,
or whose replacement is not in EFO, gets branch "other" and no replaced_by.
Annotations that still point at an obsolete ID (GWAS Catalog mappings, for
one) can so still be given a branch.

Usage: term_branches.py LIVE.csv OBSOLETE.csv -o OUT.csv
"""

import argparse
import csv
from collections import defaultdict

OBO = "http://purl.obolibrary.org/obo/"
# CURIE prefixes whose terms do not live under OBO.
PREFIXES = {
    "EFO": "http://www.ebi.ac.uk/efo/EFO_",
    "Orphanet": "http://www.orpha.net/ORDO/Orphanet_",
}


def to_iri(value):
    """An IRI for a term-replaced-by value: an IRI, an IRI string or a CURIE."""
    value = value.strip()
    if "://" in value:
        return value
    prefix, sep, local = value.partition(":")
    if not sep or not prefix or not local:
        return value
    return PREFIXES.get(prefix, OBO + prefix + "_") + local


def read_csv(path, columns):
    with open(path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        missing = [c for c in columns if c not in (reader.fieldnames or [])]
        if missing:
            raise SystemExit(f"{path}: missing column(s) {', '.join(missing)}")
        return list(reader)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("live")
    parser.add_argument("obsolete")
    parser.add_argument("-o", "--output", required=True)
    args = parser.parse_args()

    live_label = {}
    live_branches = defaultdict(set)
    for row in read_csv(args.live, ["term", "label", "branch"]):
        term = row["term"]
        live_label[term] = min(live_label.get(term, row["label"]), row["label"])
        live_branches[term].add(row["branch"])

    obsolete_label = {}
    replaced_by = defaultdict(set)
    for row in read_csv(args.obsolete, ["term", "label", "replacedBy"]):
        term = row["term"]
        obsolete_label[term] = min(obsolete_label.get(term, row["label"]), row["label"])
        if row["replacedBy"]:
            replaced_by[term].add(to_iri(row["replacedBy"]))

    def live_targets(term, seen):
        if term in live_branches:
            return {term}
        if term in seen or term not in obsolete_label:
            return set()
        targets = set()
        for replacement in replaced_by.get(term, ()):
            targets |= live_targets(replacement, seen | {term})
        return targets

    rows = []
    for term, branches in live_branches.items():
        for branch in branches:
            rows.append((term, live_label[term], branch, "false", ""))
    for term, label in obsolete_label.items():
        if term in live_branches:
            continue
        targets = live_targets(term, frozenset())
        branches = set().union(*(live_branches[t] for t in targets)) or {"other"}
        for branch in branches:
            rows.append((term, label, branch, "true", "|".join(sorted(targets))))
    rows.sort(key=lambda r: (r[0], r[2]))

    with open(args.output, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(["term", "label", "branch", "obsolete", "replaced_by"])
        writer.writerows(rows)


if __name__ == "__main__":
    main()
