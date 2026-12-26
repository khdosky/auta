#!/usr/bin/env python3
"""Inventory tracked MP3s in this repository. No external music is fetched."""
import argparse
import csv
import hashlib
import json
import re
import subprocess
import unicodedata
from collections import defaultdict
from pathlib import Path, PurePosixPath
from urllib.parse import quote, urlparse

REPO = "khdosky/auta"
BRANCH = "main"
BASE = f"https://raw.githubusercontent.com/{REPO}/{BRANCH}/"
ARTIST = "Auta MG Boy"
FOLDER_NAMES = {"Bayana-album": "Bayana", "Taurari-album": "Taurari", "gambiza": "Gambiza"}
TITLE_OVERRIDES = {
    "Auta_Mg_Boy___Auta_Waziri_aa_zaura_zauna_da_shirin_ka.mp3": "Auta Waziri AA Zaura Zauna Da Shirin Ka",
    "Deemah_s_Birthday.mp3": "Deemah's Birthday",
    "Bayana-album/Auta Mg Boy Anbaki ni.mp3": "An Baki Ni",
    "Bayana-album/Auta Mg Boy Anyi miniaure.mp3": "Anyi Mini Aure",
    "Bayana-album/Auta Mg Boy Muna annabi ne.mp3": "Mu Na Annabi Ne",
}

def normalize(title):
    return "".join(c for c in unicodedata.normalize("NFKC", title).casefold() if c.isalnum())

def title_from_path(path):
    if path in TITLE_OVERRIDES:
        return TITLE_OVERRIDES[path]
    stem = PurePosixPath(path).stem
    stem = re.sub(r"[_-]+", " ", stem)
    stem = re.sub(r"^auta(?:\s+mg(?:\s+boy)?)?\s+", "", stem, flags=re.I)
    return " ".join(stem.split()).title()

def collection_from_path(path):
    parts = PurePosixPath(path).parts
    if len(parts) == 1:
        return "Singles", "singles"
    directory = parts[0]
    label = FOLDER_NAMES.get(directory, re.sub(r"[_-]+", " ", directory).strip().title())
    return label, "folder-" + hashlib.sha256(directory.encode()).hexdigest()[:16]

def read_tree(root):
    raw = subprocess.check_output(["git", "ls-tree", "-r", "-l", "-z", "HEAD"], cwd=root)
    entries = []
    for record in raw.split(b"\x00"):
        if not record:
            continue
        head, path = record.split(b"\t", 1)
        mode, kind, sha, size = head.decode("ascii").split()
        if kind == "blob" and mode in ("100644", "100755"):
            entries.append({"path": path.decode("utf-8"), "mode": mode, "type": kind,
                            "sha": sha, "size": int(size)})
    return entries

def select_files(entries):
    files = []
    for entry in entries:
        path = entry["path"]
        if (entry["type"] != "blob" or entry.get("mode") not in ("100644", "100755")
                or not path.lower().endswith(".mp3")):
            continue
        if path.startswith("/") or ".." in PurePosixPath(path).parts:
            raise ValueError(f"Unexpected tracked path: {path!r}")
        if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", entry["sha"]):
            raise ValueError(f"Unexpected hash: {entry['sha']}")
        size = entry["size"]
        if not isinstance(size, int) or size < 0:
            raise ValueError(f"Unexpected size: {size}")
        label, cid = collection_from_path(path)
        files.append({
            "path": path, "title": title_from_path(path), "artist": ARTIST,
            "collection": label, "collectionId": cid, "sizeBytes": size,
            "blobSha": entry["sha"], "audioUrl": BASE + quote(path, safe="/"),
            "durationSeconds": None,
            "source": "user_repository",
            "fileStatus": "review_small_file" if size < 1024 else "listed_not_playback_tested",
        })
    return sorted(files, key=lambda f:(f["path"].casefold(), f["path"]))

def external_records(external):
    records = []
    seen = set()
    for item in external["tracks"]:
        url = item["audioUrl"]
        parsed = urlparse(url)
        if (parsed.scheme != "https" or parsed.hostname not in ("hausaloaded.com", "file.hausaloaded.com")
                or not parsed.path.lower().endswith(".mp3") or parsed.username or parsed.password):
            raise ValueError(f"External URL must be an approved HausaLoaded HTTPS MP3: {url}")
        if url in seen:
            continue
        seen.add(url)
        album = item.get("reportedAlbum")
        cid = "reported-album-" + hashlib.sha256(album.encode()).hexdigest()[:16] if album else "singles"
        records.append({
            "id":"external-" + hashlib.sha256(url.encode()).hexdigest(),
            "title":item["title"], "artist":ARTIST, "featuredArtist":item.get("featuredArtist"),
            "collection":album or "Singles", "collectionId":cid, "collectionIds":[cid],
            "reportedAlbum":album, "reportedYear":item.get("year"), "path":None,
            "sizeBytes":None, "blobSha":None, "durationSeconds":None, "audioUrl":url,
            "source":"hausaloaded", "rightsStatus":"user_confirmed",
            "fileStatus":"url_not_playback_tested", "duplicateStatus":"uncompared_external_recording",
            "alternatePaths":[], "isPrimary":True,
        })
    return records

def build(entries, reference, external):
    files = select_files(entries)
    by_hash = defaultdict(list)
    for f in files:
        by_hash[f["blobSha"]].append(f)
    tracks = []
    for sha, group in by_hash.items():
        # Preserve an album classification when an identical blob occurs in an album and root.
        primary = sorted(group, key=lambda f:(f["collectionId"] == "singles", f["path"].casefold(), f["path"]))[0]
        track = dict(primary, id="git-" + sha, rightsStatus="not_independently_verified",
                     alternatePaths=[f["path"] for f in group if f is not primary],
                     collectionIds=sorted({f["collectionId"] for f in group}),
                     duplicateStatus="exact_duplicate_files" if len(group)>1 else "unique_blob")
        tracks.append(track)
    repository_track_count = len(tracks)
    external_sources = external_records(external)
    tracks.extend(external_sources)
    tracks.sort(key=lambda t:(t["title"].casefold(), t["id"]))
    by_title = defaultdict(list)
    for t in tracks:
        by_title[normalize(t["title"])].append(t)
    title_groups = []
    for title_key, group in sorted(by_title.items()):
        if len(group)>1:
            title_groups.append({"title":group[0]["title"],"trackIds":[t["id"] for t in group],
                                 "note":"Same normalized title, distinct repository blobs or sources. May be different versions or retagged files."})
            for t in group:
                if t["source"] == "hausaloaded":
                    t["duplicateStatus"] = "same_title_different_source"
                elif t["duplicateStatus"] == "exact_duplicate_files":
                    t["duplicateStatus"] = "exact_duplicates_and_same_title"
                else:
                    t["duplicateStatus"] = "same_title_different_recording_or_source"
    memberships = defaultdict(set)
    labels = {}
    for f in files:
        memberships[f["collectionId"]].add("git-" + f["blobSha"])
        labels[f["collectionId"]] = f["collection"]
    for f in external_sources:
        memberships[f["collectionId"]].add(f["id"])
        labels[f["collectionId"]] = f["collection"]
    collections = [{"id":cid,"name":labels[cid],"kind":"singles" if cid=="singles" else ("reported_album" if cid.startswith("reported-album-") else "folder"),
                    "trackIds":[t["id"] for t in tracks if t["id"] in ids],"trackCount":len(ids)}
                   for cid,ids in sorted(memberships.items(),key=lambda kv:(kv[0]!="singles",labels[kv[0]].casefold()))]
    track_by_id = {t["id"]:t for t in tracks}
    for f in files:
        t=track_by_id["git-"+f["blobSha"]]
        f.update(id=t["id"], isPrimary=(f["path"]==t["path"]), duplicateStatus=t["duplicateStatus"], rightsStatus=t["rightsStatus"])
    review = []
    for item in reference["titles"]:
        keys = {normalize(x) for x in [item["title"], *item.get("aliases",[])]}
        matches = [t["id"] for t in tracks if normalize(t["title"]) in keys]
        review.append({"title":item["title"],"reportedAlbum":item.get("album"),
                       "status":"title_match" if matches else "no_title_match_needs_review",
                       "matchedTrackIds":matches,
                       "externalAudioUrl":next((t["audioUrl"] for t in external_sources if t["id"] in matches), None)})
    fingerprint = hashlib.sha256(json.dumps({"files":[(f["path"],f["blobSha"],f["sizeBytes"]) for f in files],
                                             "external": external, "reference":reference},
                                             ensure_ascii=False,separators=(",",":"),sort_keys=True).encode()).hexdigest()
    return {
        "schemaVersion":1, "artist":ARTIST, "repository":REPO, "branch":BRANCH,
        "assetRevision":fingerprint,
        "fileCount":len(files), "trackCount":len(tracks),
        "repositoryTrackCount":repository_track_count, "externalTrackCount":len(external_sources),
        "sourceEntryCount":len(files)+len(external_sources),
        "totalSizeBytes":sum(f["sizeBytes"] for f in files),
        "collectionCount":len(collections),
        "exactDuplicateFileCount":len(files)-repository_track_count,
        "possibleDuplicateTitleGroupCount":len(title_groups),
        "referenceTitleCount":len(review),
        "referenceTitleMatchCount":sum(x["status"]=="title_match" for x in review),
        "authorizationNote":"The user supplied the repository and confirmed authorization for the listed HausaLoaded recordings. Repository distribution rights are not independently verified. Only publish recordings you have permission to distribute.",
        "externalAuthorization":external["authorization"],
        "metadataNote":"Repository titles and collections are inferred from filenames and folders. Reported external album, year and featured artist are provisional. Durations and playback availability are unverified.",
        "collections":collections,"tracks":tracks,"possibleDuplicateTitleGroups":title_groups,
        "files":files,"externalSources":external_sources,"referenceReview":review,
        "referenceNote":reference["note"]
    }

def safe_csv(value):
    if value is None:
        return ""
    if isinstance(value, list):
        value=" | ".join(value)
    # Prevent CSV spreadsheet formula execution from arbitrary filenames.
    if isinstance(value,str) and value.startswith(("=","+","-","@","\t","\r")):
        return "'" + value
    return value

def write_csv(path, rows, keys):
    with path.open("w",encoding="utf-8-sig",newline="") as fh:
        out=csv.DictWriter(fh,fieldnames=keys,extrasaction="ignore")
        out.writeheader()
        for row in rows:
            out.writerow({k:safe_csv(row.get(k)) for k in keys})

def write_catalogue(data, out):
    out.mkdir(parents=True,exist_ok=True)
    (out/"catalogue.json").write_text(json.dumps(data,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    write_csv(out/"catalogue.csv",data["files"]+data["externalSources"],
              ["id","title","artist","featuredArtist","collection","reportedAlbum","reportedYear","path","audioUrl","durationSeconds","sizeBytes",
               "blobSha","isPrimary","duplicateStatus","fileStatus","source","rightsStatus"])
    write_csv(out/"review.csv",data["referenceReview"],
              ["title","reportedAlbum","status","matchedTrackIds","externalAudioUrl"])

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--repo-root",type=Path,default=Path(__file__).resolve().parents[1])
    p.add_argument("--tree-json",type=Path,help="Optional trusted metadata snapshot for local reproducibility.")
    p.add_argument("--output-dir",type=Path)
    p.add_argument("--references",type=Path)
    p.add_argument("--external",type=Path)
    a=p.parse_args()
    root=a.repo_root
    ref=json.loads((a.references or root/"catalogue/reference_titles.json").read_text(encoding="utf-8"))
    if a.tree_json:
        tree=json.loads(a.tree_json.read_text(encoding="utf-8"))
        if tree.get("truncated"):
            raise SystemExit("Tree is truncated; refusing to publish an incomplete catalogue.")
        entries=tree["tree"]
    else:
        entries=read_tree(root)
    external=json.loads((a.external or root/"catalogue/external_tracks.json").read_text(encoding="utf-8"))
    data=build(entries,ref,external)
    write_catalogue(data,a.output_dir or root/"catalogue")
    print(f"{data['fileCount']} repository files, {data['repositoryTrackCount']} distinct Git blobs, "
          f"{data['externalTrackCount']} external URL entries, {data['trackCount']} total catalogue tracks, "
          f"{data['collectionCount']} collections; {data['referenceTitleMatchCount']}/{data['referenceTitleCount']} reference titles matched.")
if __name__=="__main__":
    main()
