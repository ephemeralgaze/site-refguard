import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from refguard.audit import Audit, srcset_urls

class AuditTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.root=Path(self.tmp.name)/"site"
        self.root.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def write(self,p,body=""):
        f=self.root/p
        f.parent.mkdir(parents=True,exist_ok=True)
        f.write_text(body,encoding="utf-8")

    def audit(self,base="/"):
        return Audit(self.root,base).run()

    def test_success(self):
        self.write("index.html",'<a href="guide/#a">Go</a><img src="assets/a%20b.svg?x=1">')
        self.write("guide/index.html",'<h1 id="a">Guide</h1>')
        self.write("assets/a b.svg")
        self.assertEqual(self.audit().findings,[])

    def test_case_missing_anchor_directory(self):
        self.write("index.html",'<img src="PICTURES/a.png"><img src="gone.png"><a href="page.html#no">Bad</a><a href="empty/">D</a>')
        self.write("pictures/A.png")
        self.write("page.html","<p>Hi</p>")
        (self.root/"empty").mkdir()
        self.assertEqual(sorted(f.code for f in self.audit().findings),["anchor","case","directory","missing"])

    def test_external_never_read(self):
        self.write("index.html",'<a href="https://invalid.example/x">X</a><img src="//example.invalid/y"><a href="mailto:x@example.invalid">Y</a><img src="data:image/png;base64,abc">')
        a=self.audit()
        self.assertEqual(a.external,4)
        self.assertEqual(a.findings,[])

    def test_root_escape(self):
        self.write("index.html",'<img src="../secret"><img src="%2e%2e/secret"><img src="a%00b">')
        self.assertEqual(sorted(f.code for f in self.audit().findings),["invalid","outside","outside"])

    def test_symlink_escape(self):
        outside=Path(self.tmp.name)/"private.txt"
        outside.write_text("not part of site",encoding="utf-8")
        try:
            (self.root/"link.txt").symlink_to(outside)
        except OSError:
            self.skipTest("symlinks unsupported without permissions")
        self.write("index.html",'<a href="link.txt">X</a>')
        self.assertEqual([f.code for f in self.audit().findings],["outside"])

    def test_base_path(self):
        self.write("index.html",'<img src="/demo/assets/img.svg"><a href="/unrelated">Outside deployment</a>')
        self.write("assets/img.svg")
        a=self.audit("/demo/")
        self.assertEqual(a.findings,[])
        self.assertEqual(a.skipped,1)

    def test_html_base(self):
        self.write("index.html",'<base href="docs/"><a href="help.html">Help</a><img src="img.png">')
        self.write("docs/help.html")
        self.write("docs/img.png")
        self.assertEqual(self.audit().findings,[])

    def test_base_fragment(self):
        self.write("index.html",'<base href="docs/"><a href="#intro">Jump</a>')
        self.write("docs/index.html",'<h1 id="intro">Intro</h1>')
        self.assertEqual(self.audit().findings,[])

    def test_external_base(self):
        self.write("index.html",'<base href="https://example.invalid/"><img src="foo.png">')
        a=self.audit()
        self.assertEqual(a.findings,[])
        self.assertEqual(a.external,1)

    def test_css(self):
        self.write("index.html",'<style>body { background: url(missing.png); }</style>')
        self.write("css/main.css",'/* url(nope.png) */\n@import "reset.css";\na {background:url("../img/a.svg")}\nb{background:url("oops.png")}')
        self.write("css/reset.css")
        self.write("img/a.svg")
        a=self.audit()
        self.assertEqual([(f.source,f.line,f.reference) for f in a.findings],
                         [("css/main.css",4,"oops.png"),("index.html",1,"missing.png")])

    def test_srcset(self):
        value="data:image/svg+xml,%3Csvg%3E 1x, small.png 2x, large.png 3x"
        self.assertEqual(list(srcset_urls(value)),["data:image/svg+xml,%3Csvg%3E","small.png","large.png"])
        self.write("index.html",'<img srcset="small.png 1x, large.png 2x">')
        self.write("small.png")
        self.assertEqual([f.reference for f in self.audit().findings],["large.png"])

    def test_anchor_url_decoding(self):
        self.write("index.html",'<a href="#hello%20world">Link</a><div id="hello world"></div>')
        self.assertEqual(self.audit().findings,[])

    def test_invalid_encoding(self):
        (self.root/"bad.html").write_bytes(b"\xff\xff")
        self.assertEqual([f.code for f in self.audit().findings],["unreadable"])

    def test_cli_json_and_sarif(self):
        self.write("index.html",'<img src="missing.png">')
        for fmt in ("json","sarif"):
            run=subprocess.run([sys.executable,"-m","refguard",str(self.root),"--format",fmt],capture_output=True,text=True)
            self.assertEqual(run.returncode,1)
            data=json.loads(run.stdout)
            if fmt=="json":
                self.assertEqual(data["findings"][0]["code"],"missing")
            else:
                self.assertEqual(data["runs"][0]["results"][0]["ruleId"],"missing")

    def test_baseline_line_shift_and_new_issue(self):
        self.write("index.html",'<img src="old.png">')
        baseline=self.audit().document()
        self.write("index.html",'<!-- extra line -->\n<img src="old.png">\n<img src="new.png">')
        a=self.audit().apply_baseline(baseline)
        self.assertEqual([f.reference for f in a.new_findings],["new.png"])
        self.assertEqual(a.document()["existing_findings"],1)
        self.assertEqual(len(a.sarif()["runs"][0]["results"]),1)

    def test_baseline_duplicate_occurrences(self):
        self.write("index.html",'<img src="old.png">')
        baseline=self.audit().document()
        self.write("index.html",'<img src="old.png">\n<img src="old.png">')
        a=self.audit().apply_baseline(baseline)
        self.assertEqual(len(a.new_findings),1)

    def test_baseline_cli_existing_and_invalid(self):
        self.write("index.html",'<img src="old.png">')
        baseline=Path(self.tmp.name)/"baseline.json"
        baseline.write_text(json.dumps(self.audit().document()),encoding="utf-8")
        command=[sys.executable,"-m","refguard",str(self.root),"--baseline",str(baseline),"--format","json"]
        run=subprocess.run(command,capture_output=True,text=True)
        self.assertEqual(run.returncode,0)
        self.assertEqual(json.loads(run.stdout)["existing_findings"],1)
        baseline.write_text('{"schema_version":1,"findings":[{}]}',encoding="utf-8")
        run=subprocess.run(command,capture_output=True,text=True)
        self.assertEqual(run.returncode,2)

    def test_baseline_repaired(self):
        self.write("index.html",'<img src="old.png">')
        baseline=self.audit().document()
        self.write("old.png")
        a=self.audit().apply_baseline(baseline)
        self.assertEqual(a.findings,[])
        self.assertEqual(a.new_findings,[])


    def test_duplicate_same_line_counted_by_occurrence(self):
        self.write("index.html",'<img src="x.png">')
        baseline=self.audit().document()
        self.write("index.html",'<img src="x.png"><img src="x.png">')
        a=self.audit().apply_baseline(baseline)
        self.assertEqual(len(a.findings),2)
        self.assertEqual(len(a.new_findings),1)

    def test_top_anchor_case_insensitive(self):
        self.write("index.html",'<a href="#TOP">t</a><a href="#Top">t</a>')
        self.assertEqual(self.audit().findings,[])

    def test_file_with_trailing_slash(self):
        self.write("index.html",'<a href="page.html/">p</a>')
        self.write("page.html","hi")
        self.assertEqual([f.code for f in self.audit().findings],["missing"])

    def test_css_strings_comments_and_escapes(self):
        self.write("index.html",'<link href="s.css">')
        self.write("s.css",'a{content:"url(fake.png) /*";background:url(my\\ file.png)}\n'
                           '@import"gone.css";\n'
                           'b{background:url(\\61.png)}')
        self.write("my file.png")
        self.write("a.png")
        self.assertEqual([(f.line,f.reference) for f in self.audit().findings],
                         [(2,"gone.css")])

    def test_duplicate_attribute_first_wins(self):
        self.write("index.html",'<a href="ok.html" href="gone.html">x</a>')
        self.write("ok.html")
        self.assertEqual(self.audit().findings,[])

    def test_ambiguous_case(self):
        self.write("index.html",'<img src="LOGO.svg">')
        self.write("Logo.svg")
        try:
            self.write("logo.svg")
        except OSError:
            self.skipTest("case-insensitive filesystem")
        if len(list(self.root.glob("*.svg")))<2:
            self.skipTest("case-insensitive filesystem")
        findings=self.audit().findings
        self.assertEqual([f.code for f in findings],["case"])
        self.assertIn("Ambiguous",findings[0].detail)

    def test_percent_encoded_base_path(self):
        self.write("index.html",'<img src="/my%20project/a.png">')
        self.write("a.png")
        a=self.audit("/my%20project/")
        self.assertEqual(a.findings,[])
        self.assertEqual(a.skipped,0)

    def test_symlinked_page_anchor(self):
        self.write("real.html","<p>hi</p>")
        try:
            (self.root/"link.html").symlink_to(self.root/"real.html")
        except OSError:
            self.skipTest("symlinks unsupported without permissions")
        self.write("index.html",'<a href="link.html#no">x</a>')
        self.assertEqual([f.code for f in self.audit().findings],["anchor"])

    def test_non_regular_source_does_not_block(self):
        if not hasattr(os,"mkfifo"):
            self.skipTest("mkfifo unsupported")
        try:
            os.mkfifo(self.root/"hang.html")
        except OSError:
            self.skipTest("mkfifo unsupported")
        self.assertEqual([f.code for f in self.audit().findings],["unreadable"])

    def test_baseline_with_bom_and_sarif_uri_encoding(self):
        self.write("my page.html",'<img src="x.png">')
        a=self.audit()
        uri=a.sarif()["runs"][0]["results"][0]["locations"][0]["physicalLocation"]["artifactLocation"]["uri"]
        self.assertEqual(uri,"my%20page.html")
        baseline=Path(self.tmp.name)/"baseline.json"
        baseline.write_bytes(b"\xef\xbb\xbf"+json.dumps(a.document()).encode())
        run=subprocess.run([sys.executable,"-m","refguard",str(self.root),
                            "--baseline",str(baseline)],capture_output=True,text=True)
        self.assertEqual(run.returncode,0)

    def test_css_hex_terminator_and_surrogate(self):
        self.write("s.css",r'a{background:url(\61 .png)}b{background:url(\d800.png)}')
        self.write("a.png")
        self.write("\ufffd.png")
        self.assertEqual(self.audit().findings,[])

    def test_windows_junction_outside_root(self):
        if os.name != "nt":
            self.skipTest("Windows junction-specific case")
        outside=Path(self.tmp.name)/"outside"
        outside.mkdir()
        (outside/"sentinel.html").write_text('<img src="outside-only.png">',encoding="utf-8")
        junction=self.root/"external"
        run=subprocess.run(["cmd.exe","/d","/c","mklink","/J",str(junction),str(outside)],capture_output=True)
        if run.returncode:
            self.skipTest("Junction creation unavailable")
        try:
            self.write("index.html",'<a href="external/sentinel.html">link</a>')
            audit=self.audit()
            self.assertEqual(audit.files,1)
            self.assertEqual([f.code for f in audit.findings],["outside"])
        finally:
            junction.rmdir()

    def test_report_cannot_overwrite_site(self):
        self.write("index.html",'<h1>Intact</h1>')
        target=self.root/"index.html"
        before=target.read_bytes()
        run=subprocess.run([sys.executable,"-m","refguard",str(self.root),"--output",str(target)],capture_output=True,text=True)
        self.assertEqual(run.returncode,2)
        self.assertEqual(target.read_bytes(),before)


    def test_suggestions_only_when_unique(self):
        self.write("index.html",'<img src="assets/bannerr.png"><img src="assets/zzzz.png">'
                                '<a href="#Intro">x</a><h1 id="intro">t</h1>')
        self.write("assets/banner.png")
        by_ref={f.reference:f.suggestion for f in self.audit().findings}
        self.assertEqual(by_ref["assets/bannerr.png"],"Did you mean: assets/banner.png")
        self.assertEqual(by_ref["assets/zzzz.png"],"")
        self.assertEqual(by_ref["#Intro"],"Did you mean: #intro")

    def test_suggestion_index_htm_and_backslash(self):
        self.write("index.html",'<a href="guide/">g</a><img src="assets\\a.png">')
        self.write("guide/index.htm","hi")
        self.write("assets/a.png")
        suggestions=[f.suggestion for f in self.audit().findings]
        self.assertIn("Found index.htm; add or rename it to index.html",suggestions)
        self.assertIn("Did you mean: assets/a.png",suggestions)

    def test_multiline_tag_attribute_lines(self):
        self.write("index.html",'<img\n alt="x"\n src="gone.png">'
                                '<div\n style="background:url(gone2.png)">x</div>')
        self.assertEqual([(f.line,f.reference) for f in self.audit().findings],
                         [(3,"gone.png"),(4,"gone2.png")])

    def test_html_css_boundary_parsing(self):
        # Entities, foreign content, picture/srcset, template and noscript
        # content, CSS custom properties and image-set() are all checked;
        # script/comment text is not.
        self.write("index.html",
                   '<a href="a&amp;b.html">x</a>'
                   '<svg><image href="gone.svg"/></svg>'
                   '<picture><source srcset="gone.webp"><img src="ok.png"></picture>'
                   '<template><img src="gone-template.png"></template>'
                   '<noscript><img src="gone-noscript.png"></noscript>'
                   '<script>var s="<img src=gone-script.png>";</script>'
                   '<!-- <img src="gone-comment.png"> -->'
                   '<link href="s.css">')
        self.write("a&b.html")
        self.write("ok.png")
        self.write("s.css",':root{--x:url(gone-var.png)}'
                           'a{background:image-set(url(gone-set.png) 1x)}'
                           '@import "gone-import.css" screen;')
        refs={f.reference for f in self.audit().findings}
        self.assertEqual(refs,{"gone.svg","gone.webp","gone-template.png",
                               "gone-noscript.png","gone-var.png","gone-set.png",
                               "gone-import.css"})

    def test_mixed_example_site(self):
        root=Path(__file__).resolve().parent.parent/"examples"/"mixed"
        a=Audit(root,"/demo/").run()
        self.assertEqual(a.files,4)
        self.assertEqual(len(a.refs),15)
        self.assertEqual(a.external,1)
        self.assertEqual(sorted(f.code for f in a.findings),
                         ["anchor","case","missing","missing","outside"])
        suggestions={f.reference:f.suggestion for f in a.findings}
        self.assertEqual(suggestions["assets/bannerr.png"],
                         "Did you mean: assets/banner.png")

    def test_old_baseline_without_suggestion_field(self):
        self.write("index.html",'<img src="old.png">')
        baseline={"schema_version":1,"findings":[
            {"code":"missing","source":"index.html","line":9,
             "reference":"old.png","detail":"Not found: old.png"}]}
        a=self.audit().apply_baseline(baseline)
        self.assertEqual(a.new_findings,[])
        self.assertIn("suggestion",a.document()["findings"][0])

    def test_quoted_attribute_does_not_fake_reference_line(self):
        self.write("index.html", '<img alt="fake src=whatever"\n src="gone.png">')
        self.assertEqual([(f.line,f.reference) for f in self.audit().findings],
                         [(2,"gone.png")])

    def test_suggestions_require_complete_unique_target(self):
        self.write("index.html", '<img src="asssets/missing.png">'
                                '<img src="assets/pic.png">'
                                '<a href="#Intro-X">x</a>'
                                '<h1 id="intro-x">a</h1><h2 id="intro_x">b</h2>')
        self.write("assets/pic.jpg")
        self.write("assets/pic1.png")
        self.assertTrue(all(not f.suggestion for f in self.audit().findings))

    def test_encoded_backslash_suggestion_preserves_query(self):
        self.write("index.html", '<img src="assets%5Ca.png?encoded=%5C">')
        self.write("assets/a.png")
        self.assertEqual(self.audit().findings[0].suggestion,
                         "Did you mean: assets/a.png?encoded=%5C")

    def test_cached_targets_keep_independent_occurrences_and_fragments(self):
        self.write("index.html", '<img src="absent.png"><img src="absent.png">'
                                '<a href="guide.html#ok">a</a>'
                                '<a href="guide.html#no">b</a>')
        self.write("guide.html", '<h1 id="ok">ok</h1>')
        a=self.audit()
        self.assertEqual(sorted(f.code for f in a.findings),["anchor","missing","missing"])

    def test_suggestion_does_not_follow_outside_alias(self):
        outside=Path(self.tmp.name)/"outside"
        outside.mkdir()
        (outside/"sentinel.png").write_text("synthetic",encoding="utf-8")
        alias=self.root/"external"
        try:
            if os.name=="nt":
                result=subprocess.run(["cmd.exe","/d","/c","mklink","/J",str(alias),str(outside)],
                                      capture_output=True)
                if result.returncode:
                    self.skipTest("Junction creation unavailable")
            else:
                alias.symlink_to(outside, target_is_directory=True)
        except OSError:
            self.skipTest("Alias creation unavailable")
        try:
            self.write("index.html", '<img src="externall/sentinel.png">'
                                    '<img src="external/sentinel.png">'
                                    '<img src="external/sentinel.png">')
            findings=self.audit().findings
            self.assertEqual(sorted(f.code for f in findings),["missing","outside","outside"])
            self.assertTrue(all(not f.suggestion for f in findings))
        finally:
            if os.name=="nt":
                alias.rmdir()
            else:
                alias.unlink()

    def test_cli_clean(self):
        self.write("index.html","<h1>Clean</h1>")
        run=subprocess.run([sys.executable,"-m","refguard",str(self.root)],capture_output=True,text=True)
        self.assertEqual(run.returncode,0)

if __name__=="__main__":
    unittest.main()
