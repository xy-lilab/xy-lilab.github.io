import unittest
import xml.etree.ElementTree as ET
import io
import json
import urllib.parse
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import fetch_publications as subject


class PublicationSearchTests(unittest.TestCase):
    def response(self, count, ids):
        return io.BytesIO(json.dumps({
            "esearchresult": {"count": str(count), "idlist": ids},
        }).encode())

    def test_query_keeps_historical_papers_and_scopes_to_roster(self):
        query = subject.build_pubmed_query(["Ji Li", "Yiya Zhang"])
        self.assertIn('"Li Ji"[Author] OR "Zhang Yiya"[Author]', query)
        self.assertIn('"Central South University"[Affiliation]', query)
        self.assertIn('OR ("Xiangya Hospital"[Affiliation] AND dermatology[Affiliation])', query)
        self.assertIn("2020:3000[Date - Publication]", query)
        with self.assertRaises(ValueError):
            subject.build_pubmed_query([])

    @patch.object(subject.time, "sleep")
    @patch.object(subject.urllib.request, "urlopen")
    def test_collects_later_pages_instead_of_truncating(self, urlopen, sleep):
        urlopen.side_effect = [self.response(3, ["1", "2"]), self.response(3, ["3"])]
        self.assertEqual(subject.pubmed_search("query", retmax=2), ["1", "2", "3"])
        params = [urllib.parse.parse_qs(urllib.parse.urlsplit(c.args[0]).query)
                  for c in urlopen.call_args_list]
        self.assertEqual([p["retstart"] for p in params], [["0"], ["2"]])
        self.assertEqual(params[0]["sort"], ["pub date"])
        sleep.assert_called_once()

    @patch.object(subject.urllib.request, "urlopen")
    def test_empty_search_is_valid(self, urlopen):
        urlopen.return_value = self.response(0, [])
        self.assertEqual(subject.pubmed_search("query"), [])

    @patch.object(subject.time, "sleep")
    @patch.object(subject.urllib.request, "urlopen")
    def test_incomplete_or_unstable_results_fail_instead_of_silent_loss(self, urlopen, sleep):
        cases = [
            [self.response(10001, ["1"])],
            [self.response(3, ["1"])],
            [self.response(3, ["1", "2"]), self.response(4, ["3", "4"])],
            [self.response(3, ["1", "2"]), self.response(3, ["2"])],
        ]
        for responses in cases:
            with self.subTest(pages=len(responses)):
                urlopen.side_effect = responses
                with self.assertRaises(RuntimeError):
                    subject.pubmed_search("query", retmax=2)


class AuthorEligibilityTests(unittest.TestCase):
    def test_bilingual_surname_generates_a_stable_ascii_route_key(self):
        paper = {"authors": [{"last": "Yang 杨李"}], "year": "2025",
                 "journal_abbrev": "Genomics Proteomics Bioinformatics",
                 "title": "Macrophage Response"}
        self.assertEqual(subject.generate_bib_key(paper), "yang2025genomicspr_macropha")

    def author(self, fore="Ji", first=True, affiliation="Department of Dermatology, Xiangya Hospital"):
        return {"last": "Li", "fore": fore, "is_first": first,
                "is_last": not first, "affiliations": affiliation.lower()}

    def test_requires_full_name_and_author_specific_lab_affiliation(self):
        self.assertTrue(subject.lab_authors([self.author()], ["Ji Li"]))
        for author in (
            self.author(fore=""), self.author(fore="J"), self.author(fore="Jing"),
            self.author(affiliation="Department of Cardiology, Central South University"),
            self.author(affiliation=""),
        ):
            with self.subTest(author=author):
                self.assertFalse(subject.lab_authors([author], ["Ji Li"]))

    def test_affiliation_must_identify_the_right_institution_in_one_entry(self):
        for institution in ("The Second Xiangya Hospital", "Third Xiangya Hospital",
                            "2nd Xiangya Hospital", "Xiangya School of Medicine"):
            with self.subTest(institution=institution):
                author = self.author(affiliation=f"Department of Dermatology, {institution}")
                self.assertFalse(subject.lab_authors([author], ["Ji Li"]))
        mixed = self.author(affiliation="Dermatology, Other Hospital\nCardiology, Xiangya Hospital")
        self.assertFalse(subject.lab_authors([mixed], ["Ji Li"]))
        lab = self.author(affiliation="Hunan Key Laboratory of Aging Biology")
        self.assertTrue(subject.lab_authors([lab], ["Ji Li"]))

    def candidate(self, primary, second="", lead="Ji", proof=""):
        authors = [self.author(lead, affiliation=primary)]
        if second:
            authors.append(self.author(first=False, affiliation=second))
        return dict(authors=authors, lab_authors=subject.lab_authors(authors, ["Ji Li"]),
                    corresponding_authors="Ji Li", role_verified=proof)

    def test_primary_affiliation_is_independent_of_first_author_membership(self):
        lab = "Hunan Key Laboratory of Aging Biology"
        for primary in ("Department of Neurology, Xiangya Hospital", "Shenzhen University",
                        "Department of Dermatology, Second Xiangya Hospital"):
            for separator in ("; ", "\n"):
                paper = self.candidate(primary + separator + lab)
                self.assertEqual(subject.first_affiliation(paper), primary.lower())
                self.assertEqual(subject.attribution(paper), ("approved", "team_first_listed"))
                unrelated = self.candidate(primary + separator + lab, lead="Unknown")
                self.assertEqual(subject.attribution(unrelated)[0], "excluded")

    def test_department_is_only_a_discovery_signal(self):
        dept = "Department of Dermatology, Xiangya Hospital"
        for address in [dept, "Department of Dermatology; Hunan Engineering Research Center of Skin Health and Disease; "
                        "Hunan Key Laboratory of Skin Cancer and Psoriasis, Xiangya Hospital, Central South University"]:
            paper = self.candidate(address, lead="Other")
            self.assertEqual(subject.attribution(paper), ("excluded", "no_team_lead"))
        p = self.candidate(dept, dept, "Other", "publisher_pdf")
        p.update(corresponding_authors="Other Li", lab_collaborators="Ji Li")
        self.assertEqual(subject.attribution(p), ("excluded", "no_team_lead"))
        p.update(corresponding_authors="Other Li; Ji Li", lab_collaborators="")
        self.assertEqual(subject.attribution(p), ("approved", "team_correspondence"))
        self.assertEqual(subject.attribution(self.candidate(dept)), ("approved", "team_first_listed"))

    def test_lab_address_without_role_is_checked_separately(self):
        self.assertTrue(subject.is_lab_affiliation("Key Laboratory of the Biology of Aging of Hunan Province"))
        p = self.candidate("Dermatology, Xiangya Hospital, Hunan Key Laboratory of Aging Biology", lead="Other")
        self.assertEqual(subject.attribution(p), ("review", "check_lab_leadership"))

    def test_verified_correspondence_suffices_even_with_missing_or_foreign_first_unit(self):
        for primary in ["", "Other University"]:
            p = self.candidate(primary, "Dermatology, Xiangya Hospital", "Other")
            self.assertEqual(subject.attribution(p)[0], "review")
            p.update(role_verified="publisher_pdf", corresponding_authors="Someone Else; Ji Li")
            self.assertEqual(subject.attribution(p), ("approved", "team_correspondence"))
            p.update(corresponding_authors="", equal_contributors="Other Li; Ji Li")
            self.assertNotEqual(subject.attribution(p)[0], "approved")

    def test_duplicate_name_needs_review_even_with_lab_address(self):
        lab = "Hunan Key Laboratory of Aging Biology"
        p = self.candidate(lab, lab)
        self.assertEqual(subject.attribution(p), ("review", "ambiguous_name"))
        p["authors"][0]["affiliations"] = "Other University"
        self.assertEqual(subject.attribution(p), ("review", "ambiguous_name"))
        p["authors"][0]["collective"] = "Consortium"
        self.assertEqual(subject.attribution(p)[0], "review")

    def test_mixed_correspondence_uses_byline_not_contact_order(self):
        p = self.candidate("Other University", "Dermatology, Xiangya Hospital", "Other", "pmc_xml")
        p["authors"].append(self.author("External", False, "Other University"))
        for contacts in ["Ji Li; External Li", "External Li; Ji Li"]:
            p["corresponding_authors"] = contacts
            self.assertEqual(subject.attribution(p), ("review", "mixed_correspondence"))
        p["authors"][1:] = reversed(p["authors"][1:])
        self.assertEqual(subject.attribution(p), ("approved", "team_correspondence"))
        p["role_verified"] = ""
        self.assertEqual(subject.attribution(p), ("review", "verify_correspondence"))

    def test_independent_first_or_all_team_contacts_do_not_require_last_position(self):
        p = self.candidate("Other University", "Dermatology, Xiangya Hospital", "Other", "pmc_xml")
        p["authors"] += [self.author("Second", False), self.author("External", False, "Other University")]
        p.update(lab_authors=["Ji Li", "Second Li"], corresponding_authors="Second Li; Ji Li")
        self.assertEqual(subject.attribution(p), ("approved", "team_correspondence"))
        p.update(corresponding_authors="Ji Li; External Li", verified_first_author="Other Li")
        self.assertEqual(subject.attribution(p), ("approved", "team_first_listed"))

    def test_last_position_is_a_candidate(self):
        self.assertEqual(subject.lab_authors([self.author(first=False)], ["Ji Li"]), ["Ji Li"])

    def test_pubmed_extraction_does_not_invent_corresponding_author(self):
        record = ET.fromstring('''<PubmedArticle><MedlineCitation><PMID>123</PMID>
          <Article><AuthorList><Author><ForeName>Other</ForeName><LastName>Name</LastName></Author>
          <Author><ForeName>Ji</ForeName><LastName>Li</LastName></Author></AuthorList></Article>
          </MedlineCitation></PubmedArticle>''')
        self.assertEqual(subject.extract_paper_data(record)["corresponding_authors"], "")


class AbstractExtractionTests(unittest.TestCase):
    def test_preserves_comparisons_and_inline_scientific_text(self):
        text = "p &lt; 0.05 and p &gt; 0.01 for CO<sub>2</sub>"
        self.assertEqual(subject.normalize_text(text), "p < 0.05 and p > 0.01 for CO2")

    def test_joins_all_labelled_pubmed_sections(self):
        article = ET.fromstring(
            """
            <Article>
              <Abstract>
                <AbstractText Label="BACKGROUND">First <i>section</i>.</AbstractText>
                <AbstractText Label="METHODS">Second section.</AbstractText>
              </Abstract>
            </Article>
            """
        )

        self.assertEqual(
            subject.extract_abstract_text(article),
            "BACKGROUND: First section. METHODS: Second section.",
        )

    def test_reconstructs_openalex_abstract_in_position_order(self):
        inverted = {"world.": [1], "Hello": [0]}
        self.assertEqual(subject.decode_openalex_abstract(inverted), "Hello world.")

    def test_inserts_abstract_after_pmid(self):
        bib = """@article{example2026,
  title={Example},
  year={2026},
  doi={10.1000/example},
  pmid={123},
  category={aging},
}
"""
        updated = subject.insert_abstracts(bib, {"example2026": "An abstract."})
        self.assertIn("  pmid={123},\n  abstract={An abstract.},\n", updated)

    def test_missing_entry_includes_publication_type_for_source_filtering(self):
        bib = """@article{letter2026,
  title={Example letter},
  year={2026},
  doi={10.1000/letter},
  publication_type={letter},
}
"""
        self.assertEqual(
            subject.missing_abstract_entries(bib),
            [{
                "key": "letter2026",
                "pmid": "",
                "doi": "10.1000/letter",
                "publication_type": "letter",
            }],
        )

    def test_retracted_papers_are_not_public_abstract_candidates(self):
        bib = """@article{archived,
  year={2026},
  retracted={true},
  web_show={true},
  selected={true},
  clinical={true},
}
@article{visible,
  year={2026},
  retracted={false},
}
"""
        self.assertEqual([p["key"] for p in subject.missing_abstract_entries(bib)], ["visible"])

    def test_secondary_index_fallback_excludes_non_abstract_article_types(self):
        letter = {"doi": "10.1000/letter", "publication_type": "letter"}
        case_report = {"doi": "10.1000/case", "publication_type": "case_report"}
        original = {"doi": "10.1000/original", "publication_type": "original"}
        self.assertFalse(subject.secondary_index_fallback_allowed(letter))
        self.assertFalse(subject.secondary_index_fallback_allowed(case_report))
        self.assertTrue(subject.secondary_index_fallback_allowed(original))

    def test_maps_semantic_scholar_results_by_doi_and_removes_prefix(self):
        records = [{
            "externalIds": {"DOI": "10.1000/EXAMPLE"},
            "abstract": "Abstract: A verified abstract.",
        }]
        self.assertEqual(
            subject.semantic_scholar_abstracts_from_records(records),
            {"10.1000/example": "A verified abstract."},
        )

    def test_rejects_indexing_fragments_and_non_abstract_types(self):
        original = {"publication_type": "original"}
        correction = {"publication_type": "correction"}
        self.assertEqual(
            subject.abstract_rejection_reason(
                original,
                "The data that support this study are available on request.",
            ),
            "data-availability statement",
        )
        self.assertEqual(
            subject.abstract_rejection_reason(
                original,
                "Please note: The publisher is not responsible for the content or functionality.",
            ),
            "publisher disclaimer",
        )
        self.assertIn(
            "do not carry formal abstracts",
            subject.abstract_rejection_reason(correction, "This corrects an article."),
        )
        self.assertEqual(
            subject.abstract_rejection_reason(original, "A genuine research abstract."),
            "",
        )

    def test_excludes_corrections_errata_and_corrigenda_as_outputs(self):
        for title in (
            "Correction: Example article",
            "Publisher Correction: Consensus guidelines on skin health",
            "Retracted: An example study",
            "Retraction of an example study",
            "Retraction Note: Example study",
            "Erratum for Example article",
            "Corrigendum to Example article",
        ):
            with self.subTest(title=title):
                self.assertFalse(subject.is_publication_output({
                    "title": title,
                    "abstract": "",
                }))
        self.assertTrue(subject.is_publication_output({
            "title": "A genuine research article",
            "abstract": "A genuine research abstract.",
        }))


class PublicationRefreshTests(unittest.TestCase):
    def record(self, pmid="1", doi="10.1000/example", kind="Journal Article"):
        return f"""<PubmedArticle>
          <MedlineCitation><PMID>{pmid}</PMID><Article>
            <Journal><Title>Example Journal</Title><ISOAbbreviation>Ex J</ISOAbbreviation>
              <JournalIssue><PubDate><MedlineDate>2026 Jan-Feb</MedlineDate></PubDate></JournalIssue>
            </Journal>
            <ArticleTitle>Example <i>study</i> with formatting.</ArticleTitle>
            <PublicationTypeList><PublicationType>{kind}</PublicationType></PublicationTypeList>
            <AuthorList>
              <Author><ForeName>Ji</ForeName><LastName>Li</LastName><Initials>J</Initials>
                <AffiliationInfo><Affiliation>Dermatology, Xiangya Hospital</Affiliation></AffiliationInfo>
              </Author>
              <Author><CollectiveName>One and Two Group</CollectiveName></Author>
              <Author><ForeName>Ming</ForeName><LastName>Wu</LastName></Author>
            </AuthorList>
          </Article></MedlineCitation>
          <PubmedData><ArticleIdList><ArticleId IdType="doi">{doi}</ArticleId></ArticleIdList></PubmedData>
        </PubmedArticle>"""

    def test_outside_roster_discovery_and_student_matching(self):
        paper = subject.extract_paper_data(ET.fromstring(self.record()))
        first = paper["authors"][0]
        first.update(fore="Example", last="Student")
        paper.update(first_authors="Example Student", author_str="Student, Example")
        with patch.object(subject, "check_publisher_roles") as lookup:
            self.assertEqual(subject.select_papers("", [paper]), ("", []))
            lookup.assert_not_called()
        old = "@article{example,\n  verified_first_author={Example Student},\n}"
        first["affiliations"] = "Other University"
        self.assertEqual(subject.select_papers(old, [dict(paper)], False), (old, []))
        first["affiliations"] += "\nDermatology, Xiangya Hospital"
        _, additions = subject.select_papers(old, [paper], False)
        self.assertEqual(subject.attribution(additions[0]), ("review", "check_first_identity"))
        self.assertNotIn("verified_first_author", additions[0])
        self.assertIn("web_show={false}", subject.append_new_papers("", additions))
        additions[0]["verified_first_author"] = "Example Student"
        self.assertEqual(subject.attribution(additions[0]), ("approved", "team_first_listed"))
        self.assertIn("verified_first_author={Example Student}", subject.append_new_papers("", additions))

    def test_ambiguous_first_name_never_implies_a_role(self):
        old = "@article{example,\n  verified_first_author={Yaling Wang},\n}"
        for aff, decision in [("Other University\nDermatology, Xiangya Hospital", ("review", "check_first_identity")),
                              ("Dermatology, Xiangya Hospital", ("review", "check_first_identity"))]:
            paper = subject.extract_paper_data(ET.fromstring(self.record()))
            paper["authors"][0].update(fore="Yaling", last="Wang", affiliations=aff)
            paper.update(first_authors="Yaling Wang", author_str="Wang, Yaling")
            _, additions = subject.select_papers(old, [paper], False)
            self.assertEqual(subject.attribution(additions[0]), decision)
            self.assertNotIn("verified_first_author", additions[0])

    def test_middle_and_last_members_held_for_review_without_inventing_roles(self):
        record = ET.fromstring(self.record(doi=""))
        byline = record.find(".//AuthorList")
        byline.insert(0, ET.fromstring("<Author><ForeName>He</ForeName><LastName>Zhao</LastName></Author>"))
        byline.append(ET.fromstring("""<Author><ForeName>Ben</ForeName><LastName>Wang</LastName>
            <AffiliationInfo><Affiliation>Dermatology, Xiangya Hospital. Electronic address: test@example.org</Affiliation></AffiliationInfo>
            </Author>"""))
        paper = subject.extract_paper_data(record)
        with patch.object(subject, "load_member_names", return_value=["Ben Wang", "Ji Li"]):
            _, additions = subject.select_papers("", [paper])
            self.assertEqual(additions[0]["lab_authors"], ["Ji Li", "Ben Wang"])
            bib = subject.append_new_papers("", additions)
            self.assertIn("attribution={review}", bib)
            self.assertIn("web_show={false}", bib)
            self.assertIn("first_author={He Zhao}", bib)
            self.assertIn("lab_authors={Ji Li; Ben Wang}", bib)
            self.assertNotIn("corresponding_author=", bib)
            self.assertNotIn("lab_collaborators=", bib)
            self.assertNotIn("doi=", bib)
            self.assertEqual(subject.select_papers(bib, [paper]), (bib, []))

    def test_team_first_is_public_even_with_foreign_primary(self):
        paper = subject.extract_paper_data(ET.fromstring(self.record()))
        paper["authors"][0]["affiliations"] = "Other University; Hunan Key Laboratory of Aging Biology"
        _, separate = subject.select_papers("", [paper])
        self.assertIn("attribution_reason={team_first_listed}", subject.append_new_papers("", separate))
        paper["authors"][0]["affiliations"] = "Dermatology, Xiangya Hospital; Hunan Key Laboratory of Aging Biology"
        _, additions = subject.select_papers("", [paper])
        bib = subject.append_new_papers("", additions)
        self.assertIn("attribution={approved}", bib)
        self.assertNotIn("web_show={false}", bib)
        self.assertEqual(subject.select_papers(bib, [paper]), (bib, []))

    def test_unverified_equal_contribution_is_separate_from_confirmed_single_role(self):
        record = ET.fromstring(self.record())
        byline = record.find(".//AuthorList")
        byline[0].set("EqualContrib", "Y")
        byline.insert(0, ET.fromstring("""<Author><ForeName>Other</ForeName><LastName>Chen</LastName>
            <AffiliationInfo><Affiliation>Other University</Affiliation></AffiliationInfo></Author>"""))
        paper = subject.extract_paper_data(record)
        _, additions = subject.select_papers("", [paper], check_pmc=False)
        self.assertEqual(subject.attribution(additions[0]), ("review", "check_equal_contribution"))
        single = dict(paper, pmid="2", first_authors="Other Chen; Ji Li", role_verified="pmc_xml")
        with TemporaryDirectory() as tmp, patch.object(subject, "REPO_ROOT", Path(tmp)):
            path = Path(tmp) / "scripts"
            path.mkdir()
            self.write_summary([paper, single])
            text = (path / "new_papers_summary.md").read_text()
        self.assertIn("仅后列共同一作，单列不展示 · 1", text)
        self.assertIn("其他待核查项，暂不公开 · 1", text)
        self.assertLess(text.index("[2]"), text.index("[1]"))

    def test_shared_first_checked_before_excluding_other_institution(self):
        paper = subject.extract_paper_data(ET.fromstring(self.record()))
        paper["authors"] = [paper["authors"][2], paper["authors"][0]]
        paper["authors"][0]["affiliations"] = "Other University"
        paper.update(first_authors="Ming Wu", author_str="Wu, M. and Li, J.")
        def verify(item):
            item.update(role_verified="pmc_xml", first_authors="Ming Wu; Ji Li")
        with patch.object(subject, "check_publisher_roles", side_effect=verify):
            _, additions = subject.select_papers("", [paper])
        self.assertEqual(subject.attribution(additions[0]), ("review", "shared_first_other_institution"))
        self.assertIn("web_show={false}", subject.append_new_papers("", additions))

    def test_only_later_cofirst_needs_additional_evidence(self):
        dept = "Dermatology, Xiangya Hospital"
        paper = dict(authors=[
            dict(fore="Bei", last="Xie", affiliations="Other University"),
            dict(fore="Mengting", last="Chen", affiliations=dept),
            dict(fore="Ji", last="Li", affiliations=dept)],
            first_authors="Bei Xie; Mengting Chen", corresponding_authors="Ji Li")
        def decide():
            paper["lab_authors"] = subject.lab_authors(paper["authors"], ["Mengting Chen", "Ji Li"])
            return subject.attribution(paper)
        self.assertEqual(decide(), ("review", "verify_correspondence"))
        paper["role_verified"] = "pmc_xml"
        self.assertEqual(decide(), ("approved", "team_correspondence"))
        paper["authors"][1]["affiliations"] = "Elsewhere"
        self.assertEqual(decide(), ("approved", "team_correspondence"))
        paper["authors"][1]["affiliations"] = dept
        paper["authors"][2]["affiliations"] = "Elsewhere"
        self.assertEqual(decide(), ("review", "shared_first_other_institution"))
        paper["authors"][2]["affiliations"] = dept
        paper["first_authors"] = "Mengting Chen; Bei Xie"
        self.assertEqual(decide(), ("approved", "team_correspondence"))
        paper["first_authors"] = "Bei Xie; Mengting Chen"
        paper["authors"].insert(0, {"collective": "Aging Biomarker Consortium", "fore": "", "last": ""})
        self.assertEqual(decide(), ("approved", "team_correspondence"))
        paper["authors"].append(paper["authors"][-1])
        self.assertEqual(decide(), ("review", "ambiguous_name"))

    def test_joint_roles_outside_first_and_last_are_held_for_manual_selection(self):
        p = subject.extract_paper_data(ET.fromstring(self.record()))
        p["authors"].insert(0, dict(fore="Bei", last="Xie", affiliations="Other University"))
        p.update(lab_authors=["Ji Li"], first_authors="Bei Xie; Ji Li",
                 corresponding_authors="Ji Li; Ming Wu", role_verified="pmc_xml")
        self.assertEqual(subject.attribution(p), ("review", "mixed_correspondence"))
        self.assertIn("web_show={false}", subject.append_new_papers("", [p]))
        with TemporaryDirectory() as tmp, patch.object(subject, "REPO_ROOT", Path(tmp)):
            path = Path(tmp) / "scripts"
            path.mkdir()
            self.write_summary([p])
            report = (path / "new_papers_summary.md").read_text()
        self.assertIn("组内外共同通讯，逐篇确认后展示 · 1", report)
        self.assertIn("末位 Ming Wu", report)
        self.assertIn("仅后列共同一作，单列不展示 · 0", report)

    def test_manual_exclusion_survives_pmid_or_doi_refresh(self):
        p = subject.extract_paper_data(ET.fromstring(self.record()))
        for field in ["pmid={1}", "doi={10.1000/example}"]:
            bib = ("@article{reviewed,\n  year={2026},\n  " + field + ",\n"
                   "  attribution={excluded},\n  attribution_reason={manual_exclusion},\n"
                   "  web_show={false},\n}")
            with patch.object(subject, "check_publisher_roles") as lookup:
                self.assertEqual(subject.select_papers(bib, [dict(p)]), (bib, []))
                lookup.assert_not_called()

    def test_guideline_and_collective_are_reviewed_and_preserve_manual_decisions(self):
        paper = subject.extract_paper_data(ET.fromstring(self.record()))
        paper["title"] = "Chinese Guidelines for the Diagnosis and Treatment of Rosacea"
        paper["authors"][0]["affiliations"] = "Other University"
        paper["authors"][2]["affiliations"] = "Dermatology, Xiangya Hospital"
        with patch.object(subject, "load_member_names", return_value=["Ming Wu"]):
            _, additions = subject.select_papers("", [paper])
            self.assertEqual(subject.attribution(additions[0]), ("review", "guideline_leadership"))
            paper["authors"].insert(0, paper["authors"].pop(1))
            self.assertEqual(subject.attribution(paper), ("review", "collective_byline"))
            bib = """@article{group,
  attribution={approved},
  attribution_reason={team_led_guideline},
  year={2026},
  pmid={1},
  doi={10.1000/example},
  lab_authors={Ming Wu},
  corresponding_author={Ming Wu},
  role_verified={publisher_byline},
}"""
            self.assertEqual(subject.select_papers(bib, [paper]), (bib, []))

    def test_collective_precedes_shared_first_authors(self):
        paper = {"pmid": "456", "authors": [
            {"collective": "Aging Biomarker Consortium"},
            {"fore": "Hainan", "last": "Bao"}, {"fore": "Mengting", "last": "Chen"},
            {"fore": "Ji", "last": "Li"}]}
        meta = ET.fromstring("""<article-meta><article-id pub-id-type="pmid">456</article-id>
          <contrib-group>
            <contrib contrib-type="author"><collab>Aging Biomarker Consortium</collab></contrib>
            <contrib contrib-type="author"><name><surname>Bao</surname><given-names>Hainan</given-names></name><xref rid="eq"/></contrib>
            <contrib contrib-type="author"><name><surname>Chen</surname><given-names>Mengting</given-names></name><xref rid="eq"/></contrib>
            <contrib contrib-type="author" corresp="yes"><name><surname>Li</surname><given-names>Ji</given-names></name></contrib>
          </contrib-group>
          <author-notes><fn id="eq"><p>Contributed equally to this work.</p></fn></author-notes>
        </article-meta>""")
        self.assertEqual(subject.publisher_roles(meta, paper), {
            "first_authors": "Hainan Bao; Mengting Chen", "corresponding_authors": "Ji Li"})
        meta.find(".//collab").text = "Other Consortium"
        self.assertEqual(subject.publisher_roles(meta, paper), {})

    def test_publisher_links_co_first_and_multiple_corresponding_authors(self):
        paper = {"pmid": "123", "authors": [
            {"fore": "He", "last": "Zhao"}, {"fore": "Jin", "last": "Tang"},
            {"fore": "Ben", "last": "Wang"}, {"fore": "Ji", "last": "Li"}]}
        meta = ET.fromstring("""<article-meta><article-id pub-id-type="pmid">123</article-id>
          <contrib-group>
            <contrib contrib-type="author"><name><surname>Zhao</surname><given-names>He</given-names></name><xref rid="eq"/></contrib>
            <contrib contrib-type="author"><name><surname>Tang</surname><given-names>Jin</given-names></name><xref rid="eq"/></contrib>
            <contrib contrib-type="author" corresp="yes"><name><surname>Wang</surname><given-names>Ben</given-names></name></contrib>
            <contrib contrib-type="author"><name><surname>Li</surname><given-names>Ji</given-names></name><xref ref-type="corresp" rid="c"/></contrib>
          </contrib-group>
          <author-notes><fn id="eq"><p>These authors contributed equally.</p></fn></author-notes>
        </article-meta>""")
        self.assertEqual(subject.publisher_roles(meta, paper), {
            "first_authors": "He Zhao; Jin Tang", "corresponding_authors": "Ben Wang; Ji Li"})
        meta.find(".//fn/p").text = "These authors jointly supervised this work."
        self.assertNotIn("first_authors", subject.publisher_roles(meta, paper))
        self.assertEqual(subject.publisher_roles(meta, dict(paper, pmid="124")), {})
        paper["authors"].reverse()
        self.assertEqual(subject.publisher_roles(meta, paper), {})

    @patch.object(subject.urllib.request, "urlopen", side_effect=TimeoutError())
    def test_unavailable_pmc_does_not_exclude_new_papers(self, urlopen):
        paper = subject.extract_paper_data(ET.fromstring(self.record()))
        paper["pmcid"] = "PMC123"
        _, additions = subject.select_papers("", [paper])
        self.assertEqual(len(additions), 1)
        self.assertEqual(additions[0]["corresponding_authors"], "")

    def test_backfill_preserves_verified_fields_and_ignores_archives(self):
        paper = subject.extract_paper_data(ET.fromstring(self.record()))
        existing = """@article{a,
  doi={10.1000/example},
  pmid={1},
  year={2026},
  first_author={Ji Li; Ming Wu},
  corresponding_author={Ming Wu},
  role_verified={doc_markers},
}
"""
        updated, new = subject.select_papers(existing, [paper])
        self.assertFalse(new)
        self.assertEqual(updated.replace("  lab_authors={Ji Li},\n", ""), existing)
        self.assertEqual(subject.select_papers(updated, [paper]), (updated, []))
        for flag in ("retracted={true}", "web_show={false}", "year={2019}"):
            hidden = existing.replace("year={2026}", flag if flag.startswith("year") else flag + ",\n  year={2026}")
            self.assertEqual(subject.select_papers(hidden, [paper]), (hidden, []))

    def test_extracts_complete_title_doi_year_and_ordered_authors(self):
        paper = subject.extract_paper_data(ET.fromstring(self.record()))
        self.assertEqual(paper["title"], "Example study with formatting")
        self.assertEqual((paper["doi"], paper["year"]), ("10.1000/example", "2026"))
        self.assertEqual(paper["author_str"], "Li, J. and {One and Two Group} and Wu, Ming")
        self.assertEqual(paper["first_authors"], "Ji Li")
        self.assertTrue(subject.is_publication_output(paper))

    def test_pubmed_notices_are_rejected_even_without_title_prefix(self):
        for kind in ("Published Erratum", "Retracted Publication", "Retraction of Publication", "Retraction Notice"):
            with self.subTest(kind=kind):
                paper = subject.extract_paper_data(ET.fromstring(self.record(kind=kind)))
                self.assertFalse(subject.is_publication_output(paper))

    def test_explicit_editorial_and_letter_types_override_abstract_keywords(self):
        for kind in ("Letter", "Editorial"):
            with self.subTest(kind=kind):
                paper = subject.extract_paper_data(ET.fromstring(self.record(kind=kind)))
                paper["abstract"] = "We discuss the clinical trial results."
                entry = subject.format_bibtex_entry(paper)
                self.assertIn(f"publication_type={{{kind.lower()}}}", entry)
                self.assertNotIn("abstract={", entry)

    @patch.object(subject.urllib.request, "urlopen")
    def test_incomplete_duplicate_or_unexpected_fetch_fails(self, urlopen):
        for ids in (["1"], ["1", "1"], ["1", "3"]):
            with self.subTest(ids=ids):
                xml = "<PubmedArticleSet>" + "".join(self.record(i) for i in ids) + "</PubmedArticleSet>"
                urlopen.return_value = io.BytesIO(xml.encode())
                with self.assertRaises(RuntimeError):
                    subject.pubmed_fetch(["1", "2"])

    def setUp(self):
        self.write_summary = subject.write_summary
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "papers.bib"
        self.path.write_text("@article{old,\n  year={2017},\n}\n", encoding="utf-8")
        for mock in (
            patch.object(subject, "BIB_FILE", self.path),
            patch.object(subject, "load_member_names", return_value=["Ji Li"]),
            patch.object(subject, "write_summary"),
            patch.object(subject, "lookup_journal_metrics", return_value={}),
            patch.object(subject.time, "sleep"),
            patch("sys.stdout", new_callable=io.StringIO),
            patch("sys.argv", ["fetch_publications.py"]),
        ):
            mock.start()
            self.addCleanup(mock.stop)

    @patch.object(subject, "pubmed_search", side_effect=RuntimeError("incomplete search"))
    @patch.object(subject, "backfill_missing_abstracts", return_value="staged changes")
    def test_search_failure_after_backfill_leaves_original_untouched(self, backfill, search):
        original = self.path.read_bytes()
        with self.assertRaises(RuntimeError):
            subject.main()
        self.assertEqual(self.path.read_bytes(), original)
        subject.write_summary.assert_not_called()

    @patch.object(subject, "pubmed_search")
    @patch.object(subject, "backfill_missing_abstracts", return_value="updated abstract")
    def test_backfill_only_skips_search_and_commits_staged_text(self, backfill, search):
        with patch("sys.argv", ["fetch_publications.py", "--backfill-only"]):
            self.assertEqual(subject.main(), 0)
        search.assert_not_called()
        self.assertEqual(self.path.read_text(), "updated abstract")

    @patch.object(subject, "pubmed_search", return_value=[])
    def test_empty_search_succeeds_without_rewriting(self, search):
        before = self.path.stat().st_ino
        self.assertEqual(subject.main(), 0)
        self.assertEqual(self.path.stat().st_ino, before)
        subject.write_summary.assert_not_called()

    @patch.object(subject, "pubmed_search", return_value=["1", "2", "3"])
    @patch.object(subject.urllib.request, "urlopen")
    def test_success_is_zero_and_deduplicates_dois_and_keys(self, urlopen, search):
        records = self.record() + self.record("2", "10.1000/EXAMPLE") + self.record("3", "10.1000/other")
        urlopen.return_value = io.BytesIO(f"<PubmedArticleSet>{records}</PubmedArticleSet>".encode())
        self.assertEqual(subject.main(), 0)
        result = self.path.read_text()
        self.assertEqual(result.count("@article{"), 3)
        self.assertIn("@article{li2026exj_example,", result)
        self.assertIn("@article{li2026exj_example_3,", result)
        self.assertNotIn("pmid={2}", result)
        self.assertEqual(result.count("10.1000/example"), 1)
        subject.write_summary.assert_called_once()


if __name__ == "__main__":
    unittest.main()
