from pathlib import Path
from itertools import combinations
from collections import Counter, defaultdict
import json
import re
import unicodedata
from copy import deepcopy

from lxml import etree

ROOT = Path(__file__).resolve().parent.parent
TEI_DIR = ROOT / "tei"
OUT_DIR = ROOT / "site" / "data"

NS = {"tei": "http://www.tei-c.org/ns/1.0"}
XML_ID = "{http://www.w3.org/XML/1998/namespace}id"
XML_LANG = "{http://www.w3.org/XML/1998/namespace}lang"
PREFERRED_LANG = "it"


def text(el):
    if el is None:
        return None
    return re.sub(r"\s+", " ", "".join(el.itertext())).strip() or None


def xp(el, path):
    return el.xpath(path, namespaces=NS)


def first(el, path):
    res = xp(el, path)
    if not res:
        return None
    r = res[0]
    return text(r) if isinstance(r, etree._Element) else str(r).strip()


def refs_of(value):
    return [r.split("#")[-1] for r in (value or "").split() if r.strip()]


def slug(s):
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "_", s.lower()).strip("_")


def pick_lang(elements):
    if not elements:
        return None
    for e in elements:
        if e.get(XML_LANG) == PREFERRED_LANG:
            return text(e)
    return text(elements[0])


def labels(el):
    out = {}
    for lab in el.iterfind("tei:label", NS):
        out[lab.get(XML_LANG) or PREFERRED_LANG] = text(lab)
    return out


def idnos(el):
    return {i.get("type", "other"): text(i) for i in el.iterfind("tei:idno", NS)}


def read_persons(tree, persons):
    for p in tree.iterfind(".//tei:standOff//tei:listPerson//tei:person", NS):
        pid = p.get(XML_ID)
        if not pid or pid in persons:
            continue
        name_el = p.find("tei:persName", NS)
        persons[pid] = {
            "name": text(name_el) or pid,
            "forename": text(name_el.find("tei:forename", NS)) if name_el is not None else None,
            "surname": text(name_el.find("tei:surname", NS)) if name_el is not None else None,
            "occupation": [text(o) for o in p.iterfind("tei:occupation", NS)],
            "nationality": [r for n in p.iterfind("tei:nationality", NS)
                            for pn in n.iterfind(".//tei:placeName", NS)
                            for r in refs_of(pn.get("ref"))],
            "origin": [r for s in p.iterfind("tei:state[@type='origin']", NS)
                       for pn in s.iterfind(".//tei:placeName", NS)
                       for r in refs_of(pn.get("ref"))],
            "rank": [{"when": s.get("when"), "label": labels(s)}
                     for s in p.iterfind("tei:state[@type='rank']", NS)],
            "birth": first(p, "tei:birth/@when"),
            "death": first(p, "tei:death/@when"),
            "note": text(p.find("tei:note", NS)),
            "idno": idnos(p),
            "docs": [],
            "roles": [],
        }


def read_places(tree, places):
    for pl in tree.iterfind(".//tei:standOff//tei:listPlace//tei:place", NS):
        pid = pl.get(XML_ID)
        if not pid or pid in places:
            continue
        coords = None
        geo = text(pl.find(".//tei:geo", NS))
        if geo:
            try:
                coords = [float(x) for x in geo.replace(",", " ").split()[:2]]
            except ValueError:
                print(f"  ! {pid}: cannot read coordinates '{geo}'")
        places[pid] = {
            "name": pick_lang(pl.findall("tei:placeName", NS)) or pid,
            "names": {n.get(XML_LANG) or "": text(n) for n in pl.iterfind("tei:placeName", NS)},
            "type": pl.get("type"),
            "coords": coords,
            "note": text(pl.find("tei:note", NS)),
            "idno": idnos(pl),
            "docs": [],
            "origin_of": [],
            "nationality_of": [],
        }


def read_orgs(tree, orgs):
    for o in tree.iterfind(".//tei:standOff//tei:listOrg//tei:org", NS):
        oid = o.get(XML_ID)
        if not oid or oid in orgs:
            continue
        orgs[oid] = {
            "name": pick_lang(o.findall("tei:orgName", NS)) or oid,
            "idno": idnos(o),
            "docs": [],
        }


def read_relations(tree, relations, doc_id):
    for r in tree.iterfind(".//tei:standOff//tei:listRelation//tei:relation", NS):
        relations.append({
            "name": r.get("name") or r.get("type"),
            "active": refs_of(r.get("active")),
            "passive": refs_of(r.get("passive")),
            "mutual": refs_of(r.get("mutual")),
            "when": r.get("when") or r.get("from"),
            "source": doc_id,
        })


def plain_text(body):
    b = deepcopy(body)
    for choice in b.iter("{%s}choice" % NS["tei"]):
        for keep, drop in (("expan", "abbr"), ("reg", "orig"), ("corr", "sic")):
            if choice.find(f"tei:{keep}", NS) is not None:
                for el in choice.findall(f"tei:{drop}", NS):
                    el.getparent().remove(el)
    for el in b.iterfind(".//tei:figure", NS):
        el.getparent().remove(el)
    for el in b.iterfind(".//tei:note", NS):
        el.getparent().remove(el)
    for lb in b.iterfind(".//tei:lb", NS):
        lb.tail = " " + (lb.tail or "")
    return text(b)


def doc_langs(body):
    out = []
    for v in [body.get(XML_LANG)] + body.xpath(".//@xml:lang"):
        if v and v not in out:
            out.append(v)
    return out


def read_doc(doc_id, tree, body):
    def refs(tag):
        out = []
        for el in body.iterfind(f".//tei:{tag}[@ref]", NS):
            for r in refs_of(el.get("ref")):
                if r not in out:
                    out.append(r)
        return out

    head = body.find(".//tei:head", NS)
    route = []
    if head is not None:
        for pn in head.iterfind(".//tei:placeName[@ref]", NS):
            for r in refs_of(pn.get("ref")):
                if r not in route:
                    route.append(r)

    crew = []
    for pn in body.iterfind(".//tei:persName[@role]", NS):
        for r in refs_of(pn.get("ref")):
            crew.append({"person": r, "role": pn.get("role")})

    ships = []
    for s in body.iterfind(".//tei:name[@type='ship']", NS):
        name = text(s)
        sid = refs_of(s.get("ref"))[0] if s.get("ref") else slug(name)
        if sid not in [x["id"] for x in ships]:
            ships.append({"id": sid, "name": name})

    return {
        "id": doc_id,
        "title": first(tree, "//tei:titleStmt/tei:title"),
        "summary": first(tree, "//tei:msContents/tei:summary"),
        "shelfmark": first(tree, "//tei:msIdentifier/tei:idno[@type='shelfmark']"),
        "type": first(body, ".//tei:div/@type"),
        "date": first(tree, "//tei:correspAction[@type='sent']/tei:date/@when")
                or first(tree, "//tei:creation//tei:date/@when")
                or first(tree, "//tei:origDate/@when")
                or first(body, ".//tei:dateline//tei:date/@when")
                or first(body, ".//tei:date/@when"),
        "date_julian": first(body, ".//tei:date[@calendar='#julian']/@when-custom"),
        "place": (refs_of(first(body, ".//tei:dateline//tei:placeName/@ref")) or [None])[0],
        "ships": ships,
        "route": route,
        "crew": crew,
        "persons": refs("persName"),
        "places": refs("placeName"),
        "orgs": refs("orgName"),
        "langs": doc_langs(body),
        "text": plain_text(body),
    }


def main():
    persons, places, orgs, ships = {}, {}, {}, {}
    relations, docs = [], []
    cooc = Counter()
    unknown = defaultdict(set)

    files = sorted(TEI_DIR.glob("*.xml"))
    if not files:
        print(f"No XML files in {TEI_DIR}.")
        return

    trees = {}
    for f in files:
        try:
            trees[f.stem] = etree.parse(str(f))
        except etree.XMLSyntaxError as e:
            print(f"  ! {f.name}: XML error — {e}")

    for doc_id, t in trees.items():
        read_persons(t, persons)
        read_places(t, places)
        read_orgs(t, orgs)
        read_relations(t, relations, doc_id)

    for pid, p in persons.items():
        for key, target in (("origin", "origin_of"), ("nationality", "nationality_of")):
            for pl in p[key]:
                if pl in places:
                    places[pl][target].append(pid)
                else:
                    unknown["standOff"].add(pl)

    for doc_id, t in trees.items():
        body = t.find(".//tei:text", NS)
        if body is None:
            continue
        doc = read_doc(doc_id, t, body)
        docs.append(doc)

        for coll, ids in ((persons, doc["persons"]), (places, doc["places"]), (orgs, doc["orgs"])):
            for i in ids:
                if i in coll:
                    coll[i]["docs"].append(doc_id)
                else:
                    unknown[doc_id].add(i)

        for c in doc["crew"]:
            if c["person"] in persons:
                persons[c["person"]]["roles"].append(
                    {"doc": doc_id, "role": c["role"],
                     "ship": doc["ships"][0]["id"] if doc["ships"] else None,
                     "date": doc["date"]})

        for s in doc["ships"]:
            ship = ships.setdefault(s["id"], {"name": s["name"], "docs": [], "voyages": []})
            ship["docs"].append(doc_id)
            ship["voyages"].append({
                "doc": doc_id,
                "date": doc["date"],
                "route": doc["route"],
                "captain": next((c["person"] for c in doc["crew"] if c["role"] == "capitanio"), None),
                "crew": [c["person"] for c in doc["crew"]],
            })

        known = [p for p in doc["persons"] if p in persons]
        for a, b in combinations(sorted(known), 2):
            cooc[(a, b)] += 1

    edges = [{"from": a, "to": b, "value": n} for (a, b), n in cooc.items()]

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    outputs = {
        "persons": persons,
        "places": places,
        "orgs": orgs,
        "ships": ships,
        "docs": sorted(docs, key=lambda d: d["date"] or ""),
        "edges": edges,
        "relations": relations,
    }
    for name, data in outputs.items():
        with open(OUT_DIR / f"{name}.json", "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=1)

    print(f"Documents: {len(docs)}")
    print(f"People: {len(persons)}, places: {len(places)}, organizations: {len(orgs)}, ships: {len(ships)}")
    print(f"Relations (listRelation): {len(relations)}, edges: {len(edges)}")
    no_geo = [k for k, v in places.items() if not v["coords"] and v["type"] != "state"]
    if no_geo:
        print(f"  ! places without coordinates: {', '.join(no_geo)}")
    no_date = [d["id"] for d in docs if not d["date"]]
    if no_date:
        print(f"  ! documents without date: {', '.join(no_date)}")
    unused = [k for k, v in persons.items() if not v["docs"]]
    if unused:
        print(f"  ! persons in standOff not mentioned in any text: {', '.join(unused)}")
    for where, ids in unknown.items():
        print(f"  ! {where}: ref without standOff entry: {', '.join(sorted(ids))}")
    print(f"Ready → {OUT_DIR}")


if __name__ == "__main__":
    main()
