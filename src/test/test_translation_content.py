import unittest
from translation_content import IndexedEntries, Content
from decimal import Decimal

class TestIndexedEntries(unittest.TestCase):

    ENTRY_SUBTEXT = " " + Content.composeEntry(-2, 'subtext')

    def compose_test_entry(self, index: int|Decimal, content: str) -> str:
        return Content.composeEntry(index, content + self.ENTRY_SUBTEXT)

    def test_valid_entries(self):
        text = self.compose_test_entry(0, 'Test1') + " " + self.compose_test_entry(1, 'Test2')
        print(text)
        entries = IndexedEntries(text)
        result = list(entries)
        self.assertEqual(result, [(0, 'Test1' + self.ENTRY_SUBTEXT + ' '), (1, 'Test2' + self.ENTRY_SUBTEXT)])
        self.assertEqual(entries.remainder(), "")

    def test_empty_text(self):
        text = ""
        entries = IndexedEntries(text)
        result = list(entries)
        self.assertEqual(result, [])
        self.assertEqual(entries.remainder(), "")

    def test_no_token(self):
        text = "Invalid"
        entries = IndexedEntries(text)
        result = list(entries)
        self.assertEqual(result, [])
        self.assertEqual(entries.remainder(), text)

    def test_no_token_malformed_prefix(self):
        text = "Invalid" + self.compose_test_entry(0, 'Test')[2:]
        entries = IndexedEntries(text)
        result = list(entries)
        self.assertEqual(result, [])
        self.assertEqual(entries.remainder(), text)

    def test_malformed_prefix(self):
        text = self.compose_test_entry(0, 'Test1') + " " + "Invalid" + self.compose_test_entry(0, 'Test')[2:]
        print(text)
        entries = IndexedEntries(text)
        result = list(entries)
        self.assertEqual(result, [(0, text[6:])])
        self.assertEqual(entries.remainder(), "")

    def test_malformed_suffix(self):
        text = '|:90|InvalidTest|:81:|Test'
        entries = IndexedEntries(text)
        result = list(entries)
        self.assertEqual(result, [(1, 'Test')])
        self.assertIn(entries.remainder(), "")

    def test_negative_index(self):
        text = self.compose_test_entry(0, 'Test1') + self.compose_test_entry(3, 'Test3')
        print(text)
        entries = IndexedEntries(text)
        result = list(entries)
        self.assertEqual(result, [(0, 'Test1' + self.ENTRY_SUBTEXT), (3, 'Test3' + self.ENTRY_SUBTEXT)])
        self.assertEqual(entries.remainder(), "")

    def test_skip(self):
        text = self.compose_test_entry(1, 'Test2')
        entries = IndexedEntries(text, skip_last=True)
        result = list(entries)
        self.assertEqual(result, [])
        self.assertEqual(entries.remainder(), self.compose_test_entry(1, 'Test2'))

    def test_skip_last(self):
        text = self.compose_test_entry(0, 'Test1') + " " + self.compose_test_entry(1, 'Test2')
        entries = IndexedEntries(text, skip_last=True)
        result = list(entries)
        self.assertEqual(result, [(0, 'Test1' + self.ENTRY_SUBTEXT + ' ')])
        self.assertEqual(entries.remainder(), self.compose_test_entry(1, 'Test2'))

    def test_no_token_index_value_error(self):
        text = "|:a0:|'Test'" # need to have an integer value after ':'
        entries = IndexedEntries(text)
        result = list(entries)
        self.assertEqual(result, [])
        self.assertEqual(entries.remainder(), text)

    def test_index_value_error(self):
        text = self.compose_test_entry(0, 'Test1') + "|:a0:|'Test'" # need to have an integer value after ':'
        entries = IndexedEntries(text)
        result = list(entries)
        self.assertEqual(result, [(0, 'Test1' + self.ENTRY_SUBTEXT)])
        self.assertEqual(entries.remainder(), "|:a0:|'Test'")

    def test_decimal_index(self):
        text = self.compose_test_entry(Decimal("0.01"), 'Test1') + " " + self.compose_test_entry(Decimal("1.2"), 'Test2')
        entries = IndexedEntries(text)
        result = list(entries)
        self.assertEqual(result, [(Decimal("0.01"), 'Test1' + self.ENTRY_SUBTEXT + ' '), (Decimal("1.2"), 'Test2' + self.ENTRY_SUBTEXT)])
        self.assertEqual(entries.remainder(), "")

    def test_unclosed_quote(self):
        index = 0
        salt = Content.salt(index)
        text = f'|:{salt}{index}:|"Test'
        entries = IndexedEntries(text)
        result = list(entries)
        self.assertEqual(result, [(0, "Test")])
        self.assertEqual(entries.remainder(), "")

    def test_multiple_malformed(self):
        text = "Invalid " + "|:a:|'Test'  " + self.compose_test_entry(0, 'InvalidTest') + "  " + "|:b:|'Test2'  " + self.compose_test_entry(1, 'Test3')
        print(text)
        entries = IndexedEntries(text)
        result = list(entries)
        self.assertEqual(result, [(0, 'InvalidTest' + self.ENTRY_SUBTEXT + '  '), (1, 'Test3' + self.ENTRY_SUBTEXT)])
        self.assertEqual(entries.remainder(), "")

    def test_no_token_long_text(self):
        long_text = "This is a very long text without any index markers. " * 100
        entries = IndexedEntries(long_text)
        result = list(entries)
        self.assertEqual(result, [])
        self.assertEqual(entries.remainder(), long_text)

    def test_index_at_end(self):
        text = "Text at end " + self.compose_test_entry(0, 'Test')
        entries = IndexedEntries(text)
        result = list(entries)
        self.assertEqual(result, [(0, 'Test' + self.ENTRY_SUBTEXT)])
        self.assertEqual(entries.remainder(), "")

    def test_only_prefix(self):
        index = 0
        salt = Content.salt(index)
        text = f"|:{salt}{index}:||:-2:||:81:|"
        entries = IndexedEntries(text)
        result = list(entries)
        self.assertEqual(result, [(index, "|:-2:|"), (1, "")])
        self.assertEqual(entries.remainder(), "")

    def test_unclosed_prefix_suffix(self):
        index = 0
        salt = Content.salt(index)
        text = f"|:{salt}{index}: only unclosed"
        entries = IndexedEntries(text)
        result = list(entries)
        self.assertEqual(result, [])
        self.assertEqual(entries.remainder(), text)

    def test_zero_index(self):
        text = self.compose_test_entry(0, 'Test zero')
        entries = IndexedEntries(text)
        result = list(entries)
        self.assertEqual(result, [(0, 'Test zero' + self.ENTRY_SUBTEXT)])
        self.assertEqual(entries.remainder(), "")

    def test_large_index(self):
        text = self.compose_test_entry(123456789, 'Large index')
        entries = IndexedEntries(text)
        result = list(entries)
        self.assertEqual(result, [(123456789, 'Large index' + self.ENTRY_SUBTEXT)])
        self.assertEqual(entries.remainder(), "")

    def test_mixed_valid_invalid(self):
        text = self.compose_test_entry(10, 'Valid1') + " Invalid " + self.compose_test_entry(11, 'Valid2') + "|:abc:|'Invalid'" + self.compose_test_entry(12, 'Valid3')
        entries = IndexedEntries(text)
        result = list(entries)
        self.assertEqual(result, [(10, 'Valid1' + self.ENTRY_SUBTEXT + " Invalid "), (11, 'Valid2' + self.ENTRY_SUBTEXT), (12, 'Valid3' + self.ENTRY_SUBTEXT)])
        self.assertEqual(entries.remainder(), "")

    def test_repeat_prefix(self):
        index = 10
        salt = Content.salt(index)
        text = f"|:{salt}{index}:|:|:|'Repeated'"
        entries = IndexedEntries(text)
        result = list(entries)
        self.assertEqual(result, [(index, ":|:|'Repeated'")]) # |: which is preceded by a : is not considered malformed (to cover for texts like: |:-4:|: Crime and Punishment)
        self.assertEqual(entries.remainder(), "")

    def test_repeat_suffix(self):
        index = 10
        salt = Content.salt(index)
        text = f"|:{salt}{index}::|'Repeated'"
        entries = IndexedEntries(text)
        result = list(entries)
        self.assertEqual(result, [])
        self.assertEqual(entries.remainder(), text)

    def test_unicode_characters(self):
        text = self.compose_test_entry(10, '你好世界')
        entries = IndexedEntries(text)
        result = list(entries)
        self.assertEqual(result, [(10, '你好世界' + self.ENTRY_SUBTEXT)])
        self.assertEqual(entries.remainder(), "")

    """def test_quotes_in_text(self):
        text = self.compose_test_entry(10, 'This is a "quote" test. ' + "With 'single' quotes as well.")
        print(text)
        entries = IndexedEntries(text)
        result = list(entries)
        self.assertEqual(result, [(10, 'This is a “quote” test.' + " With ‘single’ quotes as well." + self.ENTRY_SUBTEXT)]) # brackets changed to curly
        self.assertEqual(entries.remainder(), "")"""

    def test_text_starting_with_index_suffix(self):
        expected_text = ":|This starts with suffix"
        text = self.compose_test_entry(10, expected_text)
        entries = IndexedEntries(text)
        self.assertEqual(list(entries), [(10, expected_text + self.ENTRY_SUBTEXT)])
        self.assertEqual(entries.remainder(), "")

    def test_invalid_index_followed_by_valid_one(self):
        text = "|:abc:|'Invalid' " + self.compose_test_entry(10, "Valid")
        entries = IndexedEntries(text)
        self.assertEqual(list(entries), [(10, "Valid" + self.ENTRY_SUBTEXT)])
        self.assertEqual(entries.remainder(), "")

    def test_missing_quote_at_the_very_end(self):
        index = 10
        salt = Content.salt(index)
        text = f'|:{salt}{index}:|"Missing quote'
        entries = IndexedEntries(text)
        self.assertEqual(list(entries), [(index, "Missing quote")])
        self.assertEqual(entries.remainder(), "")

    def test_not_quoted(self):
        index = 10
        salt = Content.salt(index)
        text = f'|:{salt}{index}:|Missing quote'
        entries = IndexedEntries(text)
        self.assertEqual(list(entries), [(index, "Missing quote")])
        self.assertEqual(entries.remainder(), "")

    def test_just_index_prefix_and_suffix(self):
        index = 10
        salt = Content.salt(index)
        text = f"|:{salt}{index}:|"
        entries = IndexedEntries(text)
        self.assertEqual(list(entries), [(index, "")])
        self.assertEqual(entries.remainder(), "")

    def test_emoji_in_text(self):
        text = self.compose_test_entry(10, "This text has an emoji: 😊")
        entries = IndexedEntries(text)
        self.assertEqual(list(entries), [(10, "This text has an emoji: 😊" + self.ENTRY_SUBTEXT)])
        self.assertEqual(entries.remainder(), "")

    def test_repeating_same_index(self):
        text = self.compose_test_entry(10, "First") + self.compose_test_entry(10, "Second")
        entries = IndexedEntries(text)
        self.assertEqual(list(entries), [(10, "First" + self.ENTRY_SUBTEXT), (10, "Second" + self.ENTRY_SUBTEXT)])
        self.assertEqual(entries.remainder(), "")

    def test_text_with_utf8_bom(self):
        text = "\ufeff" + self.compose_test_entry(10, "Text with BOM")
        entries = IndexedEntries(text)
        self.assertEqual(list(entries), [(10, "Text with BOM" + self.ENTRY_SUBTEXT)])
        self.assertEqual(entries.remainder(), "")

class TestRealWorldCases(unittest.TestCase):

    def test_real_world_01(self):
        import translation_content
        translation_content.Content.QUOTE = "'" # type: ignore
        text = """|:425:||:-2:|\n|:-3:||:-4:|Χαιρετισμοί.|:-5:||:-6:|  |:-7:|Είσαι ο 4ος μαγικός συγγραφέας που έχει γράψει στα βιβλία μου μέχρι τώρα.|:-8:||:-9:|  |:-10:|Ακόμα το λέω μαγική γραφή, αν και η Eighteen είπε ότι ήταν παιδικό και της προκαλούσε «μια μοναδική οξεία αποστροφή».|:-11:||:-12:|  |:-13:|Είναι μεγάλη και νομίζω ότι είναι σαν τον κύριο Gull στο Ταξίδια του Young Goodman που «δεν μπορεί να χαρεί με τίποτα συνηθισμένο, όσο ικανοποιητικό κι αν είναι».|:-14:||:-15:|  |:-16:|Αυτό είναι το μόνο βιβλίο ιστοριών που μου αρέσει και μου αρέσει πάρα πολύ και αφού υπάρχει μαγική γραφή σε αυτό, εγώ το λέω μαγική γραφή, βλέπεις;|:-17:|\n\n|:326:||:-2:|\n|:-3:||:-4:|Είμαι τόσο βαριεστημένος επειδή όλα τα άλλα βιβλία είναι είτε πολύ βαρετά είτε πολύ δύσκολα, πολλά είναι και τα δύο.|:-5:||:-6:|  |:-7:|Διάβασα στο The Long Straight Path ότι η βαρεμάρα είναι ένα από τα συναισθήματα που πρέπει να εξολοθρευτούν, αλλά είναι δύσκολο.|:-8:||:-9:|  |:-10:|Είπες ότι παίζεις πολλά παιχνίδια.|:-11:||:-12:|  |:-13:|Δεν ξέρω ακριβώς τι είναι τα παιχνίδια αλλά φαίνεται πως είναι κάτι που μπορείς να κάνεις εκτός από βιβλία και τετράδιο.|:-14:||:-15:|  |:-16:|Είπες πως δεν πρέπει να πεις πολλά για τα παιχνίδια, αλλά μπορείς να μου πεις πώς να παίξω ένα παιχνίδι (είναι “παίζω ένα παιχνίδι”; Ξέρω άλλες ποικιλίες του παίζω που υπάρχουν σε κάποια βιβλία αλλά όχι για το να παίζεις παιχνίδια).|:-17:|\n\n|:227:||:-2:|\n|:-3:||:-4:|Θα χαιρόμουν πολύ να ακούσω περισσότερα από εσένα.|:-5:||:-6:|  |:-7:|Μην ανησυχείς, δεν με εκπλήσσει που είσαι η Twenty-Six.|:-8:||:-9:|  |:-10:|Ήξερα πως υπάρχουν πολύ περισσότερες, αφού η δεύτερη που έγραψε στα βιβλία μου ήταν η One Hundred Twelve.|:-11:||:-12:|  |:-13:|Έχω ρωτήσει πόσες υπάρχουν αλλά κανείς δεν ξέρει, η Eighteen είπε πως δεν υπάρχει τέλος αλλά νομίζω ότι είναι μεγάλη και ένας κύριος Gull και όλα αυτά.|:-14:||:-15:|  |:-16:|Ξέρω πως όλες οι άλλες είναι Annes, αν και θα ήθελα να μην ήταν έτσι, αν μπορούσα να γράψω σε όλους τους ανθρώπους του Young Goodman θα το λάτρευα.|:-17:||:-18:|  |:-19:|Τέλος πάντων, να 'μαι εδώ που γράφω στο τετράδιό σου και δεν μπορείς να με σταματήσεις.|:-20:||:-21:|  |:-22:|Παρακαλώ γράψε πάλι σύντομα αν θέλεις να γράψεις.|:-23:||:-24:|  |:-25:|Ξέρω ότι μπορείς να το κάνεις οποιαδήποτε στιγμή και γιατί να μην το κάνεις νωρίτερα αντί για αργότερα.|:-26:|\n\n|:128:||:-2:|Η Anne το διάβασε αυτό, και έγνεψε.|:-3:||:-4:|  |:-5:|Ένιωθε κάποιο μικρό κομμάτι της απογοητευμένο, ακόμα και μετά από τόσα, που ήταν απλώς μια ακόμα Anne;|:-6:||:-7:|  |:-8:|Εκπνέει μέσα της κάποιο κομμάτι, βλέποντας αυτούς τους γνωστούς τίτλους να εμφανίζονται στη σελίδα άλλη μια φορά;\n|:029:||:-2:|Θα ήθελε να το πιστεύει τώρα.|:-3:||:-4:|  |:-5:|Αλλά τώρα είναι δύσκολο να ξανατοποθετήσει τον εαυτό της πίσω στο μικροσκοπικό και τακτοποιημένο της σύμπαν.\n|:732:||:-2:|Ο Grant τινάχτηκε ξύπνιος από ένα όνειρο ατέλειωτου κόκκινου, και αυτή τη φορά το φεγγάρι ήταν ακριβώς έξω από το παράθυρό του.\n|:633:||:-2:|Ο Grant έγνεψε αρνητικά και ξάπλωσε ξανά στο κρεβάτι.|:-3:||:-4:|  |:-5:|Έκλεισε τα μάτια για λίγο, και μετά τα άνοιξε ξανά.|:-6:||:-7:|  |:-8:|Στον τοίχο του δωματίου του είδε μια μεγάλη φωτεινή κηλίδα από φεγγαρόφωτο, να γέρνει διαγώνια στην κορυφή, να ξεθωριάζει σιγά σιγά προς το μαύρο στην αριστερή άκρη, που ήταν κάθετη, ίσια πάνω-κάτω.|:-9:||:-10:|  |:-11:|Μέρος της κηλίδας ήταν σκεπασμένο από τη σκοτεινότερη, πλησιέστερη όψη της συρταριέρας, απόλυτα σκοτεινή μέσα αλλά φωτισμένη στις άκρες της.|:-12:||:-13:|  |:-14:|Προσπάθησε να θυμηθεί την έκταση του κόκκινου βελούδου, αλλά είχε ήδη ξεθωριάσει.\n|:534:||:-2:|Όταν ξυπνούσε και το δωμάτιο ήταν εντελώς σκοτεινό, ο Grant μπορούσε συχνά να κρατήσει τα χρώματα στο μυαλό του για λεπτά.|:-3:||:-4:|  |:-5:|Όχι τώρα, όμως.|:-6:||:-7:|  |:-8:|Ένα μέρος του, ένα γκρινιάρικο μικρό μέρος, δυσανασχετούσε με το φεγγάρι για αυτό που μόλις είχε κάνει.|:-9:||:-10:|  |:-11:|Αλλά άλλα, πιο εξελιγμένα του κομμάτια άρχιζαν να κινούνται τώρα, τα γρανάζια τους να κουμπώνουν, να βρίσκουν πρόσφυση, να γυρίζουν.\n|:435:||:-2:|Ο Grant σηκώθηκε, σταμάτησε, αναστέναξε, και βγήκε από το κρεβάτι.|:-3:||:-4:|  |:-5:|Το φεγγάρι απέφευγε το δωμάτιό του εδώ και εβδομάδες.|:-6:||:-7:|  |:-8:|Αυτό σήμαινε κάτι, ή υποτίθεται ότι σήμαινε.|:-9:||:-10:|  |:-11:|Ο Azad θα έλεγε πως ναι, τέλος πάντων.\n|:336:||:-2:|Ψαχουλεύοντας τον τοίχο προς την πόρτα, ο Grant συνειδητοποίησε έναν πνιχτό επαναλαμβανόμενο ήχο.|:-3:||:-4:|  |:-5:|Ο Azad έπαιζε πάλι πιάνο, απ’ ό,τι φαινόταν.|:-6:||:-7:|  |:-8:|Πότε ήταν η τελευταία φορά που κοιμήθηκε ο Azad;|:-9:||:-10:|  |:-11:|Ο Grant αναστέναξε και σχεδόν σκέφτηκε να ξαναγυρίσει στο κρεβάτι, να εξασφαλίσει λίγη συνειδητή ώρα μόνος του, απλός ανόθευτος χρόνος χωρίς το λαμπερό άγγιγμα του Azad.|:-12:||:-13:|  |:-14:|Αλλά ένα κύμα ενοχής και ανησυχίας διέγραψε τη σκέψη από το μυαλό του.|:-15:||:-16:|  |:-17:|Πραγματικά |:-18:||:-19:|δεν|:-20:| ήξερε πότε είχε κοιμηθεί τελευταία ο Azad.|:-21:||:-22:|  |:-23:|Και αυτός ο ανανεωμένος ενθουσιασμός για το πιάνο.|:-24:||:-25:|  |:-26:|Ειρωνικά, πειρακτικά υπονοούμενα για τον κήπο και ακόμα και τους δρόμους.|:-27:||:-28:|  |:-29:|Ήταν φαντασία του, ή είχε η λάμψη του Azad γίνει πιο άγρια σε αυτές τις τελευταίες φάσεις;|:-30:||:-31:|  |:-32:|Περισσότερη λάμψη με λιγότερο νόημα;|:-33:||:-34:|  |:-35:|Και πού θα τελείωνε αυτό;\n|:237:||:-2:|Ο Grant δεν δυσκολεύτηκε να βρει το πόμολο — στο νέο αυτό φεγγαρόφωτο έλαμπε εξυπηρετικά — και μπήκε γρήγορα στον στενό διάδρομο.|:-3:||:-4:|  |:-5:|Το ασυνήθιστο φως έκανε τη γεωμετρία του διαδρόμου καινούρια για τον Grant.|:-6:||:-7:|  |:-8:|Ξαναείδε πόσο μικρός ήταν — αν και όχι στενός, όχι αφύσικα ή κλειστοφοβικά μικρός.|:-9:||:-10:|  |:-11:||:-12:|Κανονικά|:-13:| μικρός, οικιακά μικρός.|:-14:||:-15:|  |:-16:|Ήταν ένα ωραίο σπίτι φτιαγμένο για μια μικρή οικογένεια, τελικά.|:-17:||:-18:|  |:-19:|Σε μια ωραία γειτονιά.|:-20:||:-21:|  |:-22:|Με έναν κήπο.|:-23:||:-24:|  |:-25:|Το χαλί ήταν μαλακό κάτω από τα γυμνά του πόδια.|:-26:||:-27:|  |:-28:|Ένα |:-29:||:-30:|ωραίο|:-31:| μέρος να ζεις, θα πρέπει να ήταν.|:-32:||:-33:|  |:-34:|Κι όμως ήταν ακόμα το ίδιο σπίτι.|:-35:||:-36:|  |:-37:|Παράξενο.\n|:138:||:-2:|Ο Grant προχώρησε αθόρυβα προς την κουζίνα.|:-3:||:-4:|  |:-5:|Η μουσική τώρα ήταν πιο καθαρή.|:-6:||:-7:|  |:-8:|Ένα |:-9:||:-10:|μαζούρκα;|:-11:||:-12:|  |:-13:|Ναι: πανηγυρική, επίμονη, ενοχλητική, το δεξί χέρι του Azad έτρεχε τρελά ενώ το αριστερό κρατούσε έναν ασταμάτητο ρυθμό.|:-14:||:-15:|  |:-16:|Χριστέ μου, σκέφτηκε ο Grant.|:-17:||:-18:|  |:-19:|Τι τρόπος να ξυπνήσεις.\n|:039:||:-2:|Η κουζίνα φωτιζόταν από τα δεξιά τώρα, από τα μικρά παράθυρα πάνω από το νεροχύτη, αυτά στη νότια πλευρά, όπως το παράθυρο του Grant.|:-3:||:-4:|  |:-5:|Το μεγάλο παράθυρο του σαλονιού, ακριβώς μπροστά, έφερνε σχετικά λίγο φως, αν και πλησιάζοντας μπορούσε να δει τον δρόμο από κάτω βαμμένο σε έντονο πορτοκαλί από τα φώτα του δρόμου, όπως πάντα.|:-6:||:-7:|  |:-8:|Το άδειο σπίτι απέναντι από τον δρόμο ήταν σκοτεινό, το περίγραμμά του μόλις που φαινόταν ενάντια στον ουρανό χωρίς αστέρια.\n|:940:||:-2:|«Grant!»|:-3:||:-4:|  |:-5:|Η γνώριμη φωνή ήταν καθαρή και ωμή και εκνευριστικά φιλική, σαν τη μαζούρκα που συνέχιζε ακόμη.\n|:841:||:-2:|«Όλο ζωντάνια όπως πάντα», απάντησε ο Grant.|:-3:||:-4:|  |:-5:|«Βρήκες καινούριο βιβλίο με τραγούδια στο υπόγειο, ή είναι πρωτότυπο αυτό το κομμάτι;»\n|:742:||:-2:|Ακούστηκε ένα γαβγιστό γέλιο, και η μαζούρκα σταμάτησε απότομα.|:-3:||:-4:|  |:-5:|«Ω μα τι μου λες.|:-6:||:-7:|  |:-8:|Θέλεις να μου πεις ότι ξέχασες το ‘Χορός των Jerboas’ μου;|:-9:||:-10:|  |:-11:|Ένα από τα πιο περήφανα επιτεύγματα του μικρού Azad.|:-12:||:-13:|  |:-14:|Τώρα κλαίει, μέσα μου, ο μικρός Azad.|:-15:||:-16:|  |:-17:|Κοίτα τι του έκανες.|:-18:||:-19:|  |:-20:|Τρομερό.»\n|:643:||:-2:|«Χορός των |:-3:||:-4:|Jerboas;»\n|:544:||:-2:|«Τα μικρά τρωκτικά που πηδούν, πηδούν, πηδούν στην έρημο.|:-3:||:-4:|  |:-5:|Αυτιά τόσο μεγάλα όσο τα κεφάλια τους, εκπληκτικά οξεία ακοή.|:-6:||:-7:|  |:-8:|Τέλειο ακροατήριο, σε αντίθεση με κάποιον άλλον που δεν θα ονομάσω.|:-9:||:-10:|  |:-11:|Ίσως πρέπει να αντικαταστήσω |:-12:||:-13:|εσένα|:-14:| με ένα jerboa, Grant.|:-15:||:-16:|  |:-17:|Πρέπει να το σκεφτώ το ενδεχόμενο· θα είχε τα πλεονεκτήματα και τα μειονεκτήματά του.»"""
        entries = list(IndexedEntries(text))
        for entry in entries:
            print(f"#{entry[0]}: {entry[1]}")
            for i in range(97):
                try:
                    _, t = translation_content.Content.parseEntry(entry[1], index=-2-i)
                    print(f"  {-2-i}: {t} (length={len(t)})")
                    self.assertNotIn("|:", t)
                except IndexError:
                    pass
            print()

    def test_real_world_02(self):
        text = "|:90:||:-2:||:-3:|Title|:-4:|: Crime and Punishment"
        entries = IndexedEntries(text)
        result = list(entries)
        self.assertEqual(result, [(0, "|:-2:||:-3:|Title|:-4:|: Crime and Punishment")])
        self.assertEqual(entries.remainder(), "")

    def test_real_world_03(self):
        text = """|:09:||:-2:|
|:-3:||:-4:| CHAPTER I |:-5:|

|:910:||:-2:|
|:-3:||:-4:| CHAPTER II |:-5:|

"""
        entries = IndexedEntries(text)
        result = list(entries)
        self.assertEqual(result, [(9, "|:-2:|\n|:-3:||:-4:| CHAPTER I |:-5:|\n\n"), (10, "|:-2:|\n|:-3:||:-4:| CHAPTER II |:-5:|\n\n")])
        self.assertEqual(entries.remainder(), "")

    def test_real_world_04(self):
        text = "|:51614:||:-2:||:-3:|«Αν πρόκειται να κρατήσεις τον μικρό καρφωμένο στον Minbar, το λιγότερο που\n|:41615"
        entries = IndexedEntries(text)
        result = list(entries)
        self.assertEqual(result, [(1614, "|:-2:||:-3:|«Αν πρόκειται να κρατήσεις τον μικρό καρφωμένο στον Minbar, το λιγότερο που\n")])
        self.assertEqual(entries.remainder(), "|:41615")

    def test_real_world_05(self):
        text = "|:62103:||:-2:||:-3:|«Τώρα |:-4:||:-5:|εσύ είσαι |:-6:|ο ανόητος», είπε ο Vir. Περπάτησε\nπρος τον Garibaldi |:-7:||:-8:|και του έβαλε ένα χέρι στον ώμο. «Θα σου\nφέρουμε πίσω τον David, |:-9:||:-10:|Michael. Αλλά πρέπει να το κάνουμε με τον δικό μας τρόπο.»\n|:52104:||:-2:||:-3:|«Ποιοι είμαστε εμείς;»\n|:42105"
        entries = IndexedEntries(text)
        result = list(entries)
        self.assertEqual(result, [(2103, "|:-2:||:-3:|«Τώρα |:-4:||:-5:|εσύ είσαι |:-6:|ο ανόητος», είπε ο Vir. Περπάτησε\nπρος τον Garibaldi |:-7:||:-8:|και του έβαλε ένα χέρι στον ώμο. «Θα σου\nφέρουμε πίσω τον David, |:-9:||:-10:|Michael. Αλλά πρέπει να το κάνουμε με τον δικό μας τρόπο.»\n"),
                                  (2104, "|:-2:||:-3:|«Ποιοι είμαστε εμείς;»\n")])
        self.assertEqual(entries.remainder(), "|:42105")

    def test_real_world_06(self):
        text = "|:81:|<i>Previously on</i> <i>Billions.</i>|:72:|<i>Axe swallowed it.</i>|:63:|<i>He actually closed</i>\n<i>on that money.</i>|:54:|<i>Where does that leave us?</i>|:45:|<i>It leaves you head down,</i>\n<i>eyes forward doing good work,</i>|:36:|<i>earning returns for the firm.</i>|:27:|<i>Pull him out of there!</i>|:18:|<i>I’ll give you two billion</i>\n<i>walk away money</i>|:09:|<i>for Axe Holding, the bank,</i>\n<i>and the asset management arm.</i>|:910:|<i>and you really look at it</i>\n<i>and me,</i>|:811:|<i>that you won’t</i>\n<i>even want to leave.</i>|:712:|<i>But the thing of it is we can’t,</i>\n<i>even if we want to, right?</i>|:613:|<i>and we can discuss your place</i>\n<i>in the new organization.</i>|:514:|<i>- I’m out.</i>\n<i>- Yeah. This place...</i>|:415:|<i>I’m out of here too.</i>|:316:|<i>Run.</i>|:217:|<i>If I see you here again,</i>\n<i>it’ll be to my benefit...</i>|:118:|<i>but I hope I don’t.</i>|:019:|<i>This company,</i>\n<i>formerly known as Axe Capital,</i>|:920:|<i>And you know what</i>\n<i>I do to problems.</i>|:821:|<i>- I get rid of them.</i>\n<i>- No.</i>|:722:|<i>I got rid of</i>\n<i>the guy in the chair.</i>|:623:|<i>Now how we know this to be true?</i>|:524:|<i>‘Cause I’m the one</i>\n<i>sitting in it.</i>"
        i, t = Content.parseEntry(text)
        self.assertEqual(i, 1)
        self.assertEqual(t, text[6:])
        i, t = Content.parseEntry(text, reverse=True)
        self.assertEqual(i, 24)
        self.assertEqual(t, "<i>‘Cause I’m the one</i>\n<i>sitting in it.</i>")
        text_end = len(text)
        for index in range(24, 0, -1):
            i, t = Content.parseEntry(text, index=index)
            token = Content.INDEX_PREFIX + Content.salt(index) + str(index) + Content.INDEX_SUFFIX
            text_start = text.find(token) + len(token)
            self.assertEqual(i, index)
            self.assertEqual(t, text[text_start:text_end])
            text_end = text_start - len(token)
