"""Audit static HTML/CSS references without contacting remote servers."""
from __future__ import annotations

import argparse
from bisect import bisect_left
from collections import Counter
import json
import os
import re
import stat
import sys
import unicodedata
from dataclasses import asdict, dataclass
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

RULES = {
    "missing": "Referenced local file does not exist",
    "case": "Reference does not match actual filename case",
    "outside": "Reference escapes the published root",
    "anchor": "Referenced HTML anchor does not exist",
    "directory": "Referenced directory has no index.html",
    "unreadable": "Source could not be read",
    "invalid": "Malformed local URL",
}
SKIP_DIRS = {".git", ".hg", ".svn", "node_modules", "__pycache__"}

@dataclass(frozen=True)
class Reference:
    source: str
    line: int
    value: str
    kind: str

@dataclass(frozen=True)
class Finding:
    code: str
    source: str
    line: int
    reference: str
    detail: str
    # Deterministic, actionable fix when one is certain; "" when it is not.
    # Suggestions are advice only: the scanner never modifies the site.
    suggestion: str = ""

def _css_unescape(value: str) -> str:
    """Resolve CSS backslash escapes in a string or unquoted URL token."""
    out = []
    i, n = 0, len(value)
    while i < n:
        if value[i] != "\\" or i + 1 >= n:
            out.append(value[i])
            i += 1
            continue
        nxt = value[i + 1]
        if nxt in "\r\n\f":  # line continuation inside a string
            i += 3 if nxt == "\r" and i + 2 < n and value[i + 2] == "\n" else 2
            continue
        if nxt in "0123456789abcdefABCDEF":
            j = i + 1
            while j < n and j < i + 7 and value[j] in "0123456789abcdefABCDEF":
                j += 1
            code = int(value[i + 1:j], 16)
            if j < n and value[j] in " \t\r\n\f":
                j += 2 if value[j] == "\r" and j + 1 < n and value[j + 1] == "\n" else 1
            out.append(chr(code) if 0 < code <= 0x10FFFF and not 0xD800 <= code <= 0xDFFF else "\ufffd")
            i = j
            continue
        out.append(nxt)
        i += 2
    return "".join(out)

def _css_string(text: str, i: int):
    """Return (unescaped value, index past the string) for a quoted string."""
    quote_char = text[i]
    i += 1
    start = i
    n = len(text)
    while i < n:
        char = text[i]
        if char == "\\":
            i += 2
            continue
        if char == quote_char:
            return _css_unescape(text[start:i]), i + 1
        if char in "\r\n\f":  # unterminated (bad) string ends at the newline
            break
        i += 1
    return _css_unescape(text[start:i]), i

def _css_skip_space(text: str, i: int) -> int:
    n = len(text)
    while i < n:
        if text[i].isspace():
            i += 1
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            i = n if end < 0 else end + 2
        else:
            break
    return i

def _css_escape_end(text: str, i: int) -> int:
    """Index after an escape starting at a backslash, including hex terminator."""
    n = len(text)
    j = i + 1
    if j >= n:
        return n
    if text[j] in "0123456789abcdefABCDEF":
        limit = min(n, j + 6)
        while j < limit and text[j] in "0123456789abcdefABCDEF":
            j += 1
        if j < n and text[j] in " \t\r\n\f":
            j += 2 if text[j] == "\r" and j + 1 < n and text[j + 1] == "\n" else 1
        return j
    return j + 2 if text[j] == "\r" and j + 1 < n and text[j + 1] == "\n" else j + 1


def _css_url_argument(text: str, i: int):
    """Parse a url(...) argument; i points at '('. Returns (value|None, next)."""
    n = len(text)
    j = _css_skip_space(text, i + 1)
    if j < n and text[j] in "\"'":
        value, j = _css_string(text, j)
        j = _css_skip_space(text, j)
        return (value if j < n and text[j] == ")" else None), j + 1 if j < n and text[j] == ")" else j
    start = j
    valid = True
    while j < n:
        char = text[j]
        if char == "\\":
            if j + 1 >= n or text[j + 1] in "\r\n\f":
                valid = False
            j = _css_escape_end(text, j)
            continue
        if char == ")":
            break
        if char.isspace():
            end = j
            while j < n and text[j].isspace():
                j += 1
            if j < n and text[j] == ")":
                return (_css_unescape(text[start:end]) if valid else None), j + 1
            valid = False
            continue
        if char in "\"'(":
            valid = False
        j += 1
    return (_css_unescape(text[start:j]) if valid and j < n else None), min(j + 1, n)

def _css_ident_char(char: str) -> bool:
    return char.isalnum() or char in "_-" or ord(char) > 127

def css_references(text: str, source: str, start: int = 1):
    """Yield url()/@import references, ignoring comments and plain strings."""
    newlines = [i for i, char in enumerate(text) if char == "\n"]
    i, n = 0, len(text)
    while i < n:
        if text.startswith("/*", i):
            end = text.find("*/", i + 2)
            i = n if end < 0 else end + 2
            continue
        char = text[i]
        if char in "\"'":
            _, i = _css_string(text, i)
            continue
        value = None
        end = None
        if char == "@" and text[i + 1:i + 7].lower() == "import" and (
                i + 7 >= n or not _css_ident_char(text[i + 7])):
            j = _css_skip_space(text, i + 7)
            if j < n and text[j] in "\"'":
                value, end = _css_string(text, j)
            elif text[j:j + 3].lower() == "url" and j + 3 < n and text[j + 3] == "(":
                value, end = _css_url_argument(text, j + 3)
            else:
                i = max(j, i + 1)
                continue
        elif char in "uU" and text[i:i + 3].lower() == "url" and i + 3 < n \
                and text[i + 3] == "(" and (i == 0 or not _css_ident_char(text[i - 1])
                and text[i - 1] != "\\"):
            value, end = _css_url_argument(text, i + 3)
        else:
            i += 1
            continue
        if value:
            yield Reference(source, start + bisect_left(newlines, i), value, "css")
        i = max(end, i + 1)

def srcset_urls(value: str):
    """Parse URL/descriptors, including comma-containing data URLs."""
    i, n = 0, len(value)
    while i < n:
        while i<n and (value[i].isspace() or value[i]==","):
            i += 1
        start = i
        while i<n and not value[i].isspace():
            i += 1
        token = value[start:i]
        if not token:
            break
        # Trailing commas terminate candidates without a descriptor.
        if token.endswith(","):
            token = token.rstrip(",")
            if token:
                yield token
            continue
        if token:
            yield token
        depth = 0
        while i<n:
            char=value[i]
            if char=="(":
                depth+=1
            elif char==")":
                depth=max(0,depth-1)
            elif char=="," and depth==0:
                i+=1
                break
            i+=1

class HTMLRefs(HTMLParser):
    def __init__(self, source: str):
        super().__init__(convert_charrefs=True)
        self.source = source
        self.refs: list[Reference] = []
        self.anchors: set[str] = set()
        self.style = False
        self.base: str | None = None

    def handle_starttag(self, tag, attrs):
        # Browsers keep the first of any duplicated attribute.
        unique = {}
        for attr, value in attrs:
            unique.setdefault(attr, value)
        attrs = list(unique.items())
        vals = unique
        line = self.getpos()[0]
        raw_tag = self.get_starttag_text() or ""
        # Tokenize attributes in order, consuming quoted values in full so
        # text such as alt="fake src=x" cannot masquerade as an attribute.
        tag_end = re.match(r"<[^\s/>]+", raw_tag)
        positions = {}
        if tag_end:
            pattern = re.compile(r"""([^\s=/>]+)(?:\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+))?""")
            for match in pattern.finditer(raw_tag, tag_end.end()):
                positions.setdefault(match.group(1).lower(),
                                     line + raw_tag.count("\n", 0, match.start(1)))

        def attr_line(attr):
            return positions.get(attr, line)

        if vals.get("id"):
            self.anchors.add(vals["id"])
        if tag == "a" and vals.get("name"):
            self.anchors.add(vals["name"])
        if tag == "base" and self.base is None and vals.get("href"):
            self.base = vals["href"]
        for attr, value in attrs:
            if not value:
                continue
            if attr in {"src", "href", "poster", "data", "xlink:href"}:
                if tag=="base" or (attr=="data" and tag!="object"):
                    continue
                self.refs.append(Reference(self.source,attr_line(attr),value,tag+":"+attr))
            elif attr in {"srcset","imagesrcset"}:
                self.refs.extend(Reference(self.source,attr_line(attr),v,tag+":"+attr) for v in srcset_urls(value))
            elif attr == "style":
                self.refs.extend(css_references(value,self.source,attr_line(attr)))
        if tag == "style":
            self.style=True

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if tag=="style":
            self.style=False

    def handle_data(self, data):
        if self.style:
            self.refs.extend(css_references(data,self.source,self.getpos()[0]))

class Audit:
    def __init__(self, root: Path, base_path: str = "/"):
        self.root=root.resolve()
        self.prefix=unquote(base_path).rstrip("/") or "/"
        self.html: dict[str, HTMLRefs] = {}
        self.refs: list[Reference] = []
        self.findings: list[Finding] = []
        self.external=0
        self.skipped=0
        self.files=0
        self.baseline_applied=False
        self.new_findings: list[Finding] = []
        self._directory_cache: dict[Path, tuple] = {}
        self._target_cache: dict[tuple, tuple] = {}
        self._source_base_cache: dict[str, tuple] = {}

    def add(self, code, ref, detail, suggestion=""):
        self.findings.append(Finding(code,ref.source,ref.line,ref.value,detail,suggestion))

    @staticmethod
    def linklike(path: Path) -> bool:
        """Symlinks and Windows reparse points, including directory junctions."""
        try:
            info = path.lstat()
        except OSError:
            return False
        return stat.S_ISLNK(info.st_mode) or bool(
            getattr(info, "st_file_attributes", 0)
            & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
        )

    def load(self):
        for dirpath, dirs, files in os.walk(self.root, followlinks=False):
            dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not self.linklike(Path(dirpath)/d))
            for name in sorted(files):
                file=Path(dirpath)/name
                if file.suffix.lower() not in {".html",".htm",".css"}:
                    continue
                if self.linklike(file):
                    continue
                source=file.relative_to(self.root).as_posix()
                try:
                    regular=stat.S_ISREG(file.lstat().st_mode)
                except OSError:
                    regular=False
                if not regular:
                    self.add("unreadable",Reference(source,1,"","source"),"Not a regular file")
                    continue
                try:
                    text=file.read_text(encoding="utf-8-sig")
                except (UnicodeError,OSError) as exc:
                    self.add("unreadable",Reference(source,1,"","source"),str(exc.__class__.__name__))
                    continue
                self.files+=1
                if file.suffix.lower() in {".html",".htm"}:
                    parser=HTMLRefs(source)
                    parser.feed(text)
                    parser.close()
                    self.html[source]=parser
                    self.refs.extend(parser.refs)
                else:
                    self.refs.extend(css_references(text,source))

    def source_base(self, ref):
        """Return directory, external flag, and document target for a fragment."""
        cached=self._source_base_cache.get(ref.source)
        if cached is not None:
            return cached
        result=self._source_base(ref)
        self._source_base_cache[ref.source]=result
        return result

    def _source_base(self, ref):
        source=ref.source
        source_parts=source.split("/")
        base=self.html.get(source)
        if not base or not base.base:
            return source_parts[:-1], False, source_parts
        try:
            u=urlsplit(base.base)
        except ValueError:
            return source_parts[:-1],False,source_parts
        if u.scheme or u.netloc:
            return [], True, []
        path=unquote(u.path)
        if not path:
            return source_parts[:-1],False,source_parts
        if path.startswith("/"):
            if self.prefix!="/" and not (path.startswith(self.prefix+"/") or path==self.prefix):
                return [],True,[]
            path=path[len(self.prefix):] if self.prefix!="/" else path
            parts=[]
        else:
            parts=source_parts[:-1]
        target=parts+(path.strip("/").split("/") if path.strip("/") else [])
        directory=target if not path or path.endswith("/") else target[:-1]
        return directory,False,target

    def directory(self,p):
        if p not in self._directory_cache:
            try:
                names=sorted(x.name for x in p.iterdir())
            except OSError:
                names=[]
            folded={}
            for name in names:
                folded.setdefault(name.casefold(),[]).append(name)
            self._directory_cache[p]=(names,set(names),folded)
        return self._directory_cache[p]

    def names(self,p):
        return self.directory(p)[0]

    def escapes(self,current):
        # Check symlinks and Windows reparse points (including junctions)
        # before descending. This is intended for stable build directories,
        # not as a sandbox against concurrent filesystem mutation.
        if not self.linklike(current):
            return False
        try:
            current.resolve().relative_to(self.root)
            return False
        except (ValueError,RuntimeError,OSError):
            return True


    @staticmethod
    def _edit_distance_one(a, b):
        if abs(len(a)-len(b))>1:
            return False
        if len(a)>len(b):
            a,b=b,a
        i=j=edits=0
        while i<len(a) and j<len(b):
            if a[i]==b[j]:
                i+=1; j+=1
            else:
                edits+=1
                if edits>1:
                    return False
                if len(a)==len(b):
                    i+=1
                j+=1
        return edits+(len(b)-j)<=1

    def _suggestion_target_exists(self, parts, trailing):
        # Validate the complete proposed path, never descending through an
        # out-of-root alias. Only advise on exact-case existing targets.
        current = self.root
        for part in parts:
            if part not in self.directory(current)[1]:
                return False
            current = current / part
            if self.escapes(current):
                return False
        if current.is_dir():
            if "index.html" not in self.directory(current)[1]:
                return False
            current = current / "index.html"
            if self.escapes(current):
                return False
        elif trailing:
            return False
        return current.is_file()

    def _missing_suggestion(self, names, actual, norm, index, trailing):
        """Offer only one plausible candidate with a complete in-root target."""
        part = norm[index]
        normalized = {n for n in names
                      if unicodedata.normalize("NFC", n) == unicodedata.normalize("NFC", part)}
        stem = Path(part).stem
        same_stem = {n for n in names if Path(n).stem == stem and n != part} if stem else set()
        near = {n for n in names if self._edit_distance_one(part, n)} if len(names) <= 2000 else set()
        candidates = normalized | same_stem | near
        if len(candidates) != 1:
            return ""
        components = actual + [next(iter(candidates))] + norm[index+1:]
        if not self._suggestion_target_exists(components, trailing):
            return ""
        return "Did you mean: " + "/".join(components)

    def _resolve_target(self, norm, trailing):
        """Filesystem outcome for a normalized in-root path (cached).

        Returns (code, detail, suggestion, actual_path, current, wrong_case);
        code is "" when the target is an existing regular file. Repeated
        references to the same asset are common in generated sites, and the
        outcome depends only on the normalized path, so it is memoized.
        Root-escape checks still run for every uncached path component.
        """
        key=(tuple(norm),trailing)
        if key in self._target_cache:
            return self._target_cache[key]
        current=self.root
        actual=[]
        wrong_case=False
        result=None
        for index,part in enumerate(norm):
            names,exact,folded=self.directory(current)
            if part not in exact:
                matches=folded.get(part.casefold(),[])
                if len(matches)==1:
                    part=matches[0]
                    wrong_case=True
                elif len(matches)>1:
                    result=("case","Ambiguous case: "+"/".join(norm)
                            +" matches "+", ".join(matches),"",None,None,False)
                    break
                else:
                    result=("missing","Not found: "+"/".join(norm),
                            self._missing_suggestion(names,actual,norm,index,trailing),
                            None,None,False)
                    break
            current=current/part
            actual.append(part)
            if self.escapes(current):
                result=("outside","Symlink escapes published root","",None,None,False)
                break
        if result is None:
            if current.is_dir():
                names=self.names(current)
                indices=[n for n in names if n.casefold()=="index.html"]
                if "index.html" in names:
                    index="index.html"
                elif len(indices)==1:
                    index=indices[0]
                    wrong_case=True
                else:
                    suggestion=""
                    if ("index.htm" in names and not self.escapes(current/"index.htm")
                            and (current/"index.htm").is_file() and not indices):
                        suggestion="Found index.htm; add or rename it to index.html"
                    result=("directory","Directory lacks index.html: "+"/".join(actual),
                            suggestion,None,None,False)
                if result is None:
                    current=current/index
                    actual.append(index)
                    if self.escapes(current):
                        result=("outside","Index symlink escapes published root",
                                "",None,None,False)
            elif trailing:
                result=("missing","Not a directory: "+"/".join(actual),"",None,None,False)
            if result is None and not current.is_file():
                result=("missing","Not a regular file: "+"/".join(actual),"",None,None,False)
            if result is None:
                result=("", "", "", "/".join(actual), current, wrong_case)
        self._target_cache[key]=result
        return result

    def resolve(self, ref):
        raw=ref.value.strip()
        if not raw:
            self.skipped+=1
            return
        try:
            url=urlsplit(raw)
        except ValueError:
            self.add("invalid",ref,"URL cannot be parsed")
            return
        if url.scheme or url.netloc or raw.startswith("//"):
            self.external+=1
            return
        path=unquote(url.path)
        if "\x00" in path:
            self.add("invalid",ref,"NUL in path")
            return
        if "\\" in path:
            corrected = re.sub(r"(?i)%5c|\\", "/", url.path)
            suggestion = ""
            if not corrected.startswith("//"):
                from urllib.parse import urlunsplit
                suggestion = "Did you mean: " + urlunsplit(url._replace(path=corrected))
            self.add("invalid",ref,"Use forward slashes in web URLs",suggestion)
            return
        base,external,document=self.source_base(ref)
        if external:
            self.external+=1
            return
        if not path:
            if raw.startswith("#") and ref.kind=="css":
                self.skipped+=1
                return
            parts=document
        elif path.startswith("/"):
            if self.prefix != "/":
                if path==self.prefix:
                    path="/"
                elif path.startswith(self.prefix+"/"):
                    path=path[len(self.prefix):]
                else:
                    self.skipped+=1
                    return
            parts=path.split("/")
        else:
            parts=base+path.split("/")
        norm=[]
        for part in parts:
            if part in {"","."}: continue
            if part=="..":
                if not norm:
                    self.add("outside",ref,"Path traverses above root")
                    return
                norm.pop()
            else:
                norm.append(part)
        trailing=path.endswith("/") or path.endswith("/.")
        code,detail,suggestion,actual_path,current,wrong_case=\
            self._resolve_target(norm,trailing)
        if code:
            self.add(code,ref,detail,suggestion)
            return
        if wrong_case:
            self.add("case",ref,"Use exact case: "+actual_path)
        fragment=unquote(url.fragment)
        if fragment and fragment.casefold()!="top":
            target=actual_path
            if target not in self.html:
                # A symlinked page is scanned under its real in-root path.
                try:
                    target=current.resolve().relative_to(self.root).as_posix()
                except (ValueError,RuntimeError,OSError):
                    target=actual_path
            if target in self.html and fragment not in self.html[target].anchors:
                anchors=self.html[target].anchors
                squashed=lambda value: value.casefold().replace("-","_").replace(" ","_")
                matches=[a for a in anchors if squashed(a)==squashed(fragment)]
                suggestion="Did you mean: #"+quote(matches[0], safe="") if len(matches)==1 else ""
                self.add("anchor",ref,"No matching id/name in "+actual_path+"#"+fragment,
                         suggestion)
    def run(self):
        self.load()
        for ref in self.refs:
            self.resolve(ref)
        # Duplicate identical references are often generated by asset pipelines.
        self.findings=sorted(self.findings,key=lambda f:(f.source,f.line,f.code,f.reference,f.detail))
        self.new_findings=list(self.findings)
        return self

    @staticmethod
    def fingerprint(finding):
        # Line numbers can shift when unrelated text is inserted. Keep occurrence
        # counts so a second copy of a known broken URL still counts as new.
        return (finding.source, finding.code, finding.reference, finding.detail)

    def apply_baseline(self, data):
        if not isinstance(data, dict) or type(data.get("schema_version")) is not int or data["schema_version"]!=1 or not isinstance(data.get("findings"),list):
            raise ValueError("baseline must be a RefGuard JSON report, schema_version 1")
        previous=Counter()
        for row in data["findings"]:
            if not isinstance(row,dict) or not all(isinstance(row.get(k),str) for k in ("source","code","reference","detail")) or row["code"] not in RULES or type(row.get("line")) is not int or row["line"]<1:
                raise ValueError("baseline contains an invalid finding")
            previous[self.fingerprint(Finding(**{k:row[k] for k in ("source","line","code","reference","detail")}))]+=1
        self.new_findings=[]
        self.baseline_applied=True
        for finding in self.findings:
            key=self.fingerprint(finding)
            if previous[key]:
                previous[key]-=1
            else:
                self.new_findings.append(finding)
        return self

    def document(self):
        return {"schema_version":1,"files_scanned":self.files,"references_scanned":len(self.refs),
                "external_skipped":self.external,"other_skipped":self.skipped,
                "baseline_applied":self.baseline_applied,
                "existing_findings":len(self.findings)-len(self.new_findings),
                "new_findings":[asdict(f) for f in self.new_findings],
                "findings":[asdict(f) for f in self.findings]}

    def sarif(self):
        return {"$schema":"https://json.schemastore.org/sarif-2.1.0.json","version":"2.1.0",
                "runs":[{"tool":{"driver":{"name":"Site RefGuard","version":"0.1.0","rules":[
                    {"id":code,"shortDescription":{"text":name}} for code,name in RULES.items()]}},
                    "properties":{"baselineApplied":self.baseline_applied,"existingFindings":len(self.findings)-len(self.new_findings)},
                    "results":[{"ruleId":f.code,"level":"error",
                      "message":{"text":f.reference+" — "+f.detail+(" ("+f.suggestion+")" if f.suggestion else "")},
                      "locations":[{"physicalLocation":{"artifactLocation":{"uri":quote(f.source,safe="/")},
                      "region":{"startLine":max(1,f.line)}}}]} for f in self.new_findings]}]}

def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root",type=Path,help="directory containing generated site files")
    parser.add_argument("--base-path",default="/",help="published subpath, for example /my-project/")
    parser.add_argument("--format",choices=("text","json","sarif"),default="text")
    parser.add_argument("--output",type=Path,help="write report to file instead of stdout")
    parser.add_argument("--baseline",type=Path,help="JSON report of previously known issues; fail only on new findings")
    args=parser.parse_args(argv)
    if not args.root.is_dir():
        parser.error("root must be an existing directory")
    decoded_base=unquote(args.base_path)
    if not decoded_base.startswith("/") or any(c in decoded_base for c in ("?","#","\\",":","//")) or ".." in decoded_base.split("/"):
        parser.error("base-path must be a local absolute URL path")
    audit=Audit(args.root,args.base_path).run()
    if args.baseline:
        try:
            audit.apply_baseline(json.loads(args.baseline.read_text(encoding="utf-8-sig")))
        except (OSError,UnicodeError,ValueError) as exc:
            print(f"Cannot read baseline: {exc}", file=sys.stderr)
            return 2
    if args.format=="json":
        report=json.dumps(audit.document(),ensure_ascii=False,indent=2)
    elif args.format=="sarif":
        report=json.dumps(audit.sarif(),ensure_ascii=False,indent=2)
    else:
        lines=[f"{f.source}:{f.line}: [{f.code}] {f.reference!r}: {f.detail}"
               + (f" ({f.suggestion})" if f.suggestion else "")
               for f in audit.new_findings]
        lines.append(f"Scanned {audit.files} files / {len(audit.refs)} references; {audit.external} external skipped; {len(audit.findings)} finding(s).")
        if audit.baseline_applied:
            lines.append(f"Baseline: {len(audit.findings)-len(audit.new_findings)} known; {len(audit.new_findings)} new finding(s).")
        report="\n".join(lines)
    if args.output:
        try:
            # Keep scanning strictly read-only, even when someone mistakenly
            # supplies a source or asset as an output destination.
            out = args.output.resolve()
            if out == audit.root or out.is_relative_to(audit.root):
                print("Report output must be outside the scanned site root", file=sys.stderr)
                return 2
            args.output.write_text(report+"\n",encoding="utf-8")
        except (OSError, RuntimeError, ValueError) as e:
            print(f"Cannot write report: {e}",file=sys.stderr)
            return 2
    else:
        print(report)
    return 1 if audit.new_findings else 0
