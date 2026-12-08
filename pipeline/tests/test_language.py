import unittest

from starisk.language import detect, tag


class DetectTest(unittest.TestCase):
    def test_english_from_a_course_description(self):
        self.assertEqual(
            detect(
                "Machine Learning",
                "This course will teach you the fundamentals, and you will learn how to apply them from your own data.",
            ),
            "en",
        )

    def test_latin_languages_are_told_apart_by_their_stopwords(self):
        cases = {
            "es": (
                "En este curso, los estudiantes podrán conocer para qué sirve el análisis "
                "de datos. Aprenderás a leer los resultados, a distinguir las métricas más "
                "útiles y a construir un informe sobre los datos."
            ),
            "pt": "Você vai aprender com este curso as aulas mais importantes para trabalhar com dados.",
            "fr": "Ce cours vous permettra de travailler avec les outils les plus utilisés dans le domaine.",
            "de": "In diesem Kurs werden Sie lernen, mit den Werkzeugen für die Analyse nicht nur zu lesen.",
            "it": "In questo corso che vedremo come lavorare per con gli strumenti più usati non solo.",
        }
        for expected, description in cases.items():
            self.assertEqual(detect("Corso", description), expected, expected)

    def test_shared_function_words_do_not_cancel_a_verdict(self):
        # "para", "como" and "sobre" are Spanish *and* Portuguese. Counting them for
        # both is what left this obviously Spanish course untagged (es 13, pt 7).
        self.assertEqual(
            detect(
                "Aprendiendo a aprender para jóvenes",
                "Aprender a aprender para Jóvenes es para ti, para darte una visión práctica "
                "de cómo aprender más profundamente y con menos frustración.",
            ),
            "es",
        )

    def test_a_portuguese_title_survives_its_english_alias(self):
        # Coursera brackets an English name into the title and mixes some English
        # into the blurb; the row still reads Portuguese, and the table says so.
        self.assertEqual(
            detect(
                "Aprendendo a aprender: ferramentas mentais poderosas (em Português) "
                "[Learning How to Learn]",
                "Este curso dá-lhe acesso fácil a técnicas de aprendizagem que você pode usar. "
                "Vamos aprender sobre a forma como o cérebro usa dois modos e não é necessário mais.",
            ),
            "pt",
        )

    def test_a_one_hour_project_blurb_is_enough(self):
        self.assertEqual(
            detect(
                "Creando tu primera app con ReactJS",
                "En este proyecto de 1 hora, aprenderás a construir tu primera aplicación.",
            ),
            "es",
        )

    def test_scripts_decide_on_their_own(self):
        self.assertEqual(detect("离散优化建模高阶篇 Advanced Modeling for Discrete Optimization", ""), "zh")
        self.assertEqual(detect("データ分析", "このコースではデータを扱います"), "ja")
        self.assertEqual(detect("데이터 분석을 통한 해답 찾기", ""), "ko")
        self.assertEqual(detect("إدارة المشروعات في أجايل", ""), "ar")
        self.assertEqual(detect("विचार-विमर्श करने और योजना बनाने के लिए एआई", ""), "hi")

    def test_cyrillic_separates_ukrainian_from_russian(self):
        self.assertEqual(detect("Біти і байти комп’ютерної мережі", ""), "uk")
        self.assertEqual(detect("Машинное обучение и анализ данных", ""), "ru")

    def test_a_short_or_mixed_text_stays_untagged(self):
        # No margin, no tag: the field is a claim and "unknown" is a fine answer.
        self.assertIsNone(detect("Café", ""))
        self.assertIsNone(detect("R Programming Capstone", "R Programming Capstone"))
        self.assertIsNone(detect("", ""))
        self.assertIsNone(detect(None, None))

    def test_a_single_borrowed_word_is_not_a_language(self):
        # "curso" is Spanish and Portuguese both, and one distinct word is not
        # enough to turn a record into a claim.
        self.assertIsNone(detect("O curso", ""))


class TagTest(unittest.TestCase):
    def test_sets_language_and_leaves_unknowns_absent(self):
        records = {
            "learn/en": {
                "title": "Machine Learning",
                "description": "This course will teach you the fundamentals and you will learn from data.",
            },
            "learn/zh": {"title": "人工智慧：機器學習與理論基礎", "description": ""},
            "learn/短": {"title": "Café", "description": ""},
        }

        tagged, changed = tag(records)

        self.assertEqual(records["learn/en"]["language"], "en")
        self.assertEqual(records["learn/zh"]["language"], "zh")
        self.assertNotIn("language", records["learn/短"])
        self.assertEqual((tagged, changed), (2, 2))

    def test_rerunning_changes_nothing(self):
        records = {
            "learn/en": {
                "title": "Machine Learning",
                "description": "This course will teach you the fundamentals and you will learn from data.",
            }
        }
        tag(records)

        _, changed = tag(records)

        self.assertEqual(changed, 0)

    def test_a_stale_tag_is_removed_when_the_text_no_longer_says(self):
        records = {"learn/x": {"title": "Café", "language": "es"}}

        _, changed = tag(records)

        self.assertNotIn("language", records["learn/x"])
        self.assertEqual(changed, 1)


if __name__ == "__main__":
    unittest.main()
