from bibrb import latex as L


def test_to_text():
    s = r"Koteck{\'y}, Roman and M{\"u}ller and Erd{\H{o}}s \c{c} \v{S}va \'{\i} {\o}ksendal Nathana\"el"
    assert L.to_text(s) == "Kotecký, Roman and Müller and Erdős ç Šva í øksendal Nathanaël"


def test_to_latex():
    assert L.to_latex("Erdős Müller Šváb Øksendal Íñigo") == \
        r"Erd{\H{o}}s M{\"u}ller {\v{S}}v{\'a}b {\O}ksendal {\'I}{\~n}igo"


def test_protect():
    assert L.protect_capitals("Log-Sobolev inequality for the sinh-Gordon model on $\\mathbb{R}^d$ {Gauss}") == \
        "Log-{S}obolev inequality for the sinh-{G}ordon model on $\\mathbb{R}^d$ {Gauss}"


def test_names():
    assert L.pdf_basename(["Abdesselam", "Rivasseau"], "Explicit fermionic tree expansions") == \
        "Abdesselam-Rivasseau--Explicit-fermionic-tree-expansions"
    assert L.split_authors(r"Adams, Stefan and Koteck{\'y}, Roman and {Bob and Alice}") == \
        ["Adams, Stefan", "Kotecký, Roman", "Bob and Alice"]
    assert L.last_name("Jan van der Berg") == "van der Berg"


def test_arxiv_re():
    f = lambda s: L.ARXIV_RE.search(s).group(1)
    assert f("https___doi.org_10.48550_arxiv.2609.08980 - x") == "2609.08980"
    assert f("1309.1380v2.pdf") == "1309.1380"
    assert f("math-ph/0101001") == "math-ph/0101001"


def test_pdf_basename_all_authors():
    names = ["Abdelghani", "Bauerschmidt", "Bodineau", "Dagallier", "Müller"]
    assert L.pdf_basename(names, "This is the title") == \
        "Abdelghani-Bauerschmidt-Bodineau-Dagallier-Muller--This-is-the-title"
    long = L.pdf_basename(["Author%d" % i for i in range(40)], "word " * 100)
    assert len(long) <= 200 and long.endswith("word") and "-et-al--" in long
