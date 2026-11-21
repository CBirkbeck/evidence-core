"""Context: what sources other than the library say about its declarations.

Four small formats, none specific to one library, each read here and checked against a dataset:

* **topics**, a TOML file of ``[[topic]]`` entries: ``id``, ``title``, ``section`` (a top-level topic)
  or ``parent``, ``featured``, ``summary``, ``synonyms``, ``roadmap``, and ``folders``: for each
  library, paths relative to its root (folders, or single files without ``.lean``). A module
  belongs to the topic with the longest path containing it.
* **literature**, Literature Links annotations (JSON lines, mathlib-initiative/literature-links): a
  numbered result of a work, and the declaration that corresponds to it, or none when nothing
  formalizes it yet. An extension holding a list of ``items`` names the plan items citing the result.
* **papers**, the formalizations of papers built on the library (a JSON list): ``title``,
  ``authors``, ``source``, ``arxiv``, ``site``, ``statements`` (counts by status) and ``items``, what a
  paper used from the library or brought to it, a declaration named in backquotes in an item's
  ``link``.
* **plans**, roadmaps (a JSON list): ``id``, ``title``, ``scope``, and ``layers`` of ``items``
  (``id``, ``title``, ``text``).

Libraries are named as a site names them (``LML``), and a site maps each name to a package of the
dataset (``LeanMachineLearning``), whose roots the dataset records.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from .dataset import Dataset


# --- topics ----------------------------------------------------------------------------------------

class TopicsError(ValueError):
    pass


def load_topics(path: str | Path) -> list[dict]:
    """The topics of a topics file, checked: unique ids, a section or a parent, parents that exist."""
    import tomllib
    data = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    topics = data.get("topic", [])
    ids = [t.get("id") for t in topics]
    if any(not i for i in ids) or len(set(ids)) != len(ids):
        raise TopicsError("every topic needs an id, and ids are unique")
    for t in topics:
        if not t.get("title"):
            raise TopicsError(f"topic {t['id']}: no title")
        if ("section" in t) == ("parent" in t):
            raise TopicsError(f"topic {t['id']}: give a section or a parent, not both")
        if "parent" in t and t["parent"] not in ids:
            raise TopicsError(f"topic {t['id']}: no topic {t['parent']}")
    return topics


def module_path(module: str, roots: list[str]) -> str | None:
    """A module's path relative to the root it is under (``Identification/TrackAndStop``), ``""`` for
    a root's own module, None when it is under none of them."""
    for r in sorted(roots, key=len, reverse=True):
        if module == r:
            return ""
        if module.startswith(r + "."):
            return module[len(r) + 1:].replace(".", "/")
    return None


def package_roots(ds: Dataset) -> dict[str, list[str]]:
    """The roots of each of the dataset's project packages: ``meta.packages[].roots``, or for a
    dataset of one root, ``library.root`` for ``library.package``."""
    roots = {p["name"]: list(p.get("roots", [])) for p in ds.packages if p.get("project")}
    if not roots:
        lib = ds.meta.get("library", {})
        if lib.get("package") and lib.get("root"):
            roots[lib["package"]] = [lib["root"]]
    return roots


@dataclass
class TopicMap:
    """Each project module's topic, and what no topic claims."""
    topics: list[dict]
    of_module: dict[str, str] = field(default_factory=dict)
    unclaimed: list[str] = field(default_factory=list)       # modules no topic claims
    unused: list[tuple[str, str]] = field(default_factory=list)   # (library, path) that matches no module

    def by_id(self) -> dict[str, dict]:
        return {t["id"]: t for t in self.topics}

    def children(self, tid: str) -> list[dict]:
        return [t for t in self.topics if t.get("parent") == tid]

    def lineage(self, tid: str) -> list[str]:
        """The topic and its ancestors, the topic first."""
        by, out = self.by_id(), []
        while tid and tid not in out:
            out.append(tid)
            tid = by.get(tid, {}).get("parent")
        return out


def assign_topics(ds: Dataset, topics: list[dict], libraries: dict[str, str]) -> TopicMap:
    """Each project module's topic. ``libraries`` maps a library's name in the topics file to its
    package in the dataset (``{"LML": "LeanMachineLearning"}``)."""
    roots = package_roots(ds)
    entries: dict[str, list[tuple[str, str]]] = {}
    for t in topics:
        for lib, paths in (t.get("folders") or {}).items():
            pkg = libraries.get(lib)
            if pkg is None:
                raise TopicsError(f"topic {t['id']}: no library {lib} in the site's libraries")
            entries.setdefault(pkg, []).extend((p.strip("/"), t["id"]) for p in paths)
    tm = TopicMap(topics)
    used: set[tuple[str, str]] = set()
    pkg_of_module = {m["name"]: None for m in ds.modules}
    for d in ds.decls:
        if d.is_project and d.module in pkg_of_module:
            pkg_of_module[d.module] = d.package
    for mod, pkg in sorted(pkg_of_module.items()):
        if pkg is None:
            continue
        path = module_path(mod, roots.get(pkg, []))
        if path is None or path == "":
            continue
        best = None
        for e, tid in entries.get(pkg, []):
            if path == e or path.startswith(e + "/"):
                if best is None or len(e) > len(best[0]):
                    best = (e, tid)
        if best:
            tm.of_module[mod] = best[1]
            used.add((pkg, best[0]))
        else:
            tm.unclaimed.append(mod)
    name_of = {v: k for k, v in libraries.items()}
    tm.unused = sorted((name_of[pkg], e) for pkg, es in entries.items() for e, _ in es if (pkg, e) not in used)
    return tm


# --- literature ------------------------------------------------------------------------------------

@dataclass
class Result:
    """A numbered result of a work (``Theorem 14``): the declarations that correspond to it, and the
    plan items that cite it."""
    label: str
    kind: str = ""
    decls: list[str] = field(default_factory=list)
    items: list[str] = field(default_factory=list)


@dataclass
class Work:
    key: str
    title: str = ""
    authors: list[str] = field(default_factory=list)
    year: int | None = None
    venue: str = ""
    uri: str = ""
    results: dict[str, Result] = field(default_factory=dict)


@dataclass
class Literature:
    works: dict[str, Work] = field(default_factory=dict)
    #: declaration → [(work key, result label)]
    by_decl: dict[str, list[tuple[str, str]]] = field(default_factory=dict)
    #: plan item → [(work key, result label)]
    by_item: dict[str, list[tuple[str, str]]] = field(default_factory=dict)


def _authors(citation: dict) -> list[str]:
    return [a.get("family") or a.get("literal") or "" for a in citation.get("author", []) if a]


def load_literature(path: str | Path) -> Literature:
    """Literature Links annotations, by work and by declaration."""
    lit = Literature()
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        a = json.loads(line)
        subject = (a.get("subject") or [{}])[0]
        cit = subject.get("citation") or {}
        key = cit.get("id") or (a.get("id", "").split(":", 1)[0])
        label = (subject.get("location") or {}).get("label") or subject.get("title") or a.get("id", "")
        w = lit.works.get(key)
        if w is None:
            issued = ((cit.get("issued") or {}).get("date-parts") or [[None]])[0]
            w = lit.works[key] = Work(key, cit.get("title", ""), _authors(cit), issued[0] if issued else None,
                                      cit.get("container-title", ""), subject.get("uri", ""))
        res = w.results.setdefault(label, Result(label, a.get("kind", "")))
        for obj in a.get("object") or []:
            decl = (obj.get("location") or {}).get("declaration")
            if decl and decl not in res.decls:
                res.decls.append(decl)
                lit.by_decl.setdefault(decl, []).append((key, label))
        for ext in (a.get("extensions") or {}).values():
            if isinstance(ext, dict) and isinstance(ext.get("items"), list):
                for item in ext["items"]:
                    if item not in res.items:
                        res.items.append(item)
                        lit.by_item.setdefault(item, []).append((key, label))
    return lit


# --- papers and plans ------------------------------------------------------------------------------

_BACKQUOTED = re.compile(r"`([^`\s]+)`")


def load_papers(path: str | Path) -> list[dict]:
    """The papers, each with ``uses``: the declarations its items name."""
    papers = json.loads(Path(path).read_text(encoding="utf-8"))
    for p in papers:
        uses = []
        for item in p.get("items", []):
            for n in _BACKQUOTED.findall(item.get("link") or ""):
                if n not in uses:
                    uses.append(n)
        p["uses"] = uses
    return papers


def load_plans(path: str | Path) -> list[dict]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


# --- the check -------------------------------------------------------------------------------------

def check(ds: Dataset, topics: TopicMap | None = None, literature: Literature | None = None,
          papers: list[dict] | None = None) -> dict[str, list]:
    """What the context says that the dataset does not bear out: modules no topic claims, topic paths
    that match no module, declarations the literature or the papers name that are not in it."""
    names = {d.name for d in ds.decls}
    out: dict[str, list] = {}
    if topics is not None:
        out["unclaimed modules"] = topics.unclaimed
        out["topic paths matching nothing"] = [f"{lib}: {p}" for lib, p in topics.unused]
    if literature is not None:
        out["literature declarations not in the dataset"] = sorted(d for d in literature.by_decl if d not in names)
    if papers is not None:
        out["paper declarations not in the dataset"] = sorted({n for p in papers for n in p.get("uses", [])
                                                               if n not in names})
    return out
