"""Context files: topics, Literature Links annotations, papers and plans, checked against the
extractor's fixture (tests/vectors)."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from evidence_core import Dataset
from evidence_core import context as cx

V = Path(__file__).parent / "vectors"
B = Dataset.load(V / "fixture-b")
LIBS = {"Fix": "Fixture"}

TOPICS = """
[[topic]]
id = "all"
title = "Everything"
section = "learning"
folders = { Fix = ["Basic", "Uses"] }

[[topic]]
id = "notation"
title = "Notation"
parent = "all"
summary = "How things are written."
folders = { Fix = ["Notation", "Gone"] }
"""


def annotation(key: str, label: str, decl: str | None, items: list[str] = ()) -> dict:
    a = {"subject": [{"type": "html", "uri": f"https://example.org/{key}", "location": {"label": label},
                      "citation": {"id": key, "title": f"The work {key}", "author": [{"family": "Doe"}],
                                   "issued": {"date-parts": [[2016]]}}}],
         "object": [{"type": "lean", "location": {"declaration": decl, "module": "Fixture.Basic"}}] if decl else [],
         "kind": "theorem", "id": f"{key}:{label}"}
    if items:
        a["extensions"] = {"org.example.plans": {"items": list(items)}}
    return a


class TestContext(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def write(self, name: str, text: str) -> Path:
        (self.tmp / name).write_text(text, encoding="utf-8")
        return self.tmp / name

    def test_topics(self):
        topics = cx.load_topics(self.write("topics.toml", TOPICS))
        tm = cx.assign_topics(B, topics, LIBS)
        self.assertEqual(tm.of_module, {"Fixture.Basic": "all", "Fixture.Uses": "all", "Fixture.Notation": "notation"})
        self.assertEqual(tm.unclaimed, [])
        self.assertEqual(tm.unused, [("Fix", "Gone")])
        self.assertEqual(tm.lineage("notation"), ["notation", "all"])
        self.assertEqual([t["id"] for t in tm.children("all")], ["notation"])
        self.assertEqual(cx.check(B, tm)["topic paths matching nothing"], ["Fix: Gone"])

    def test_topics_are_checked(self):
        for bad in ('[[topic]]\nid = "a"\ntitle = "A"\n',
                    '[[topic]]\nid = "a"\ntitle = "A"\nsection = "s"\nparent = "a"\n',
                    '[[topic]]\nid = "a"\ntitle = "A"\nparent = "b"\n'):
            with self.assertRaises(cx.TopicsError):
                cx.load_topics(self.write("bad.toml", bad))

    def test_longest_path_wins(self):
        topics = cx.load_topics(self.write("t.toml", TOPICS.replace('["Basic", "Uses"]', '["Basic", "Uses", ""]')
                                .replace('["Notation", "Gone"]', '["Notation"]')))
        tm = cx.assign_topics(B, topics, LIBS)
        self.assertEqual(tm.of_module["Fixture.Notation"], "notation")

    def test_module_path(self):
        self.assertEqual(cx.module_path("A.B.C", ["A"]), "B/C")
        self.assertEqual(cx.module_path("A", ["A"]), "")
        self.assertEqual(cx.module_path("AB.C", ["A"]), None)
        self.assertEqual(cx.package_roots(B), {"Fixture": ["Fixture"]})

    def test_literature(self):
        rows = [annotation("W1", "Theorem 2", "Fixture.double_zero", ["Plan 1.1"]),
                annotation("W1", "Lemma 3", None, ["Plan 1.2"]),
                annotation("W2", "Theorem 1", "Fixture.nowhere")]
        lit = cx.load_literature(self.write("a.jsonl", "\n".join(json.dumps(r) for r in rows) + "\n"))
        w = lit.works["W1"]
        self.assertEqual((w.title, w.authors, w.year), ("The work W1", ["Doe"], 2016))
        self.assertEqual(w.results["Theorem 2"].decls, ["Fixture.double_zero"])
        self.assertEqual(w.results["Lemma 3"].decls, [])
        self.assertEqual(lit.by_decl["Fixture.double_zero"], [("W1", "Theorem 2")])
        self.assertEqual(lit.by_item["Plan 1.2"], [("W1", "Lemma 3")])
        self.assertEqual(cx.check(B, literature=lit)["literature declarations not in the dataset"], ["Fixture.nowhere"])

    def test_papers(self):
        papers = [{"title": "P", "items": [{"id": "R1", "link": "`Fixture.double_zero`"},
                                           {"id": "R2", "link": "Plan 1.1"},
                                           {"id": "R3", "link": "`Fixture.gone`"}]}]
        ps = cx.load_papers(self.write("papers.json", json.dumps(papers)))
        self.assertEqual(ps[0]["uses"], ["Fixture.double_zero", "Fixture.gone"])
        self.assertEqual(cx.check(B, papers=ps)["paper declarations not in the dataset"], ["Fixture.gone"])


if __name__ == "__main__":
    unittest.main()
