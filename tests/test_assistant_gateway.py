"""Client HTTP de l'assistant contre un vrai serveur local qui imite l'API, test de connexion (Internet / API),
règle des adresses locales et fichier de réglages."""
import json
import os
import socket
import stat
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from suivi.adapters.driven.assistant_settings import SETTINGS_FILE, JsonFileAssistantSettings
from suivi.adapters.driven.http_assistant import HttpAssistantGateway
from suivi.application.dto import AssistantSettings, Connectivity, ToolCall
from suivi.application.errors import AssistantError, StorageError
from suivi.domain.services.network import is_local_host

TOKEN = "jeton-de-test-1234567890"
PAYLOAD = {"question": "Bonjour ?", "format": "texte", "historique": [], "contexte": {"date_du_jour": "2026-12-03"}}


class StubApi(BaseHTTPRequestHandler):
    """Répond selon `plan` : (code, corps JSON ou texte brut, en-têtes, délai en secondes). Garde les requêtes reçues."""
    plan = (200, {}, {}, 0)
    seen = []

    def log_message(self, *args):
        pass

    def _reply(self):
        code, body, headers, delay = StubApi.plan
        time.sleep(delay)
        raw = body.encode() if isinstance(body, str) else json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        for key, value in headers.items():
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        StubApi.seen.append(("GET", self.path, dict(self.headers), None))
        self._reply()

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        StubApi.seen.append(("POST", self.path, dict(self.headers), json.loads(body)))
        self._reply()


class QuietServer(ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        pass                    # le client qui a abandonné (délai dépassé) ne doit pas polluer la sortie des tests


class GatewayTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = QuietServer(("127.0.0.1", 0), StubApi)
        cls.url = f"http://127.0.0.1:{cls.server.server_address[1]}"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        StubApi.seen = []
        self.respond(200, {})
        self.gateway = HttpAssistantGateway(chat_timeout=0.6, probe_timeout=0.5)

    @staticmethod
    def respond(code, body, headers=None, delay=0):
        StubApi.plan = (code, body, headers or {}, delay)

    def chat(self):
        return self.gateway.chat(self.url, TOKEN, PAYLOAD)

    def failure(self, code, body="", headers=None):
        self.respond(code, body, headers)
        with self.assertRaises(AssistantError) as raised:
            self.chat()
        return raised.exception

    # ---- succès --------------------------------------------------------------------------------------------
    def test_reponse_et_requete(self):
        self.respond(200, {"reponse": "  Bonjour Thierry !  ", "suggestions": [" Et ensuite ? ", "", 5, "a", "b", "c"],
                           "modele": "gemini-test", "en_cache": True})
        answer = self.chat()
        self.assertEqual((answer.text, answer.model, answer.cached), ("Bonjour Thierry !", "gemini-test", True))
        self.assertEqual(answer.suggestions, ("Et ensuite ?", "a", "b"))                      # nettoyées, 3 au plus
        method, path, headers, body = StubApi.seen[0]
        self.assertEqual((method, path), ("POST", "/chat"))
        self.assertEqual(headers["Authorization"], f"Bearer {TOKEN}")
        self.assertTrue(headers["Content-Type"].startswith("application/json"))
        self.assertEqual(body, PAYLOAD)

    def test_appels_d_outils(self):
        self.respond(200, {"reponse": "", "suggestions": [], "modele": "gemini-test", "en_cache": False, "appels_outils": [
            {"id": "c1", "nom": "resume_mensuel", "arguments": {"mois": "2026-05"}, "signature": "c2lnbmF0dXJl"},
            {"id": None, "nom": "periode_disponible", "arguments": {}, "signature": None},
            {"nom": "x", "arguments": "illisible"}, {"nom": ""}, {"nom": 5}, "pas un objet"]})
        answer = self.chat()
        self.assertEqual(answer.text, "")
        self.assertEqual(answer.calls, (ToolCall("resume_mensuel", {"mois": "2026-05"}, "c1", "c2lnbmF0dXJl"),
                                        ToolCall("periode_disponible", {}, None, None), ToolCall("x", {}, None, None)))

    def test_ni_reponse_ni_appels(self):
        for body in ({"reponse": "", "appels_outils": []}, {"reponse": "", "appels_outils": ["pas un objet"]}):
            self.respond(200, body)
            with self.assertRaises(AssistantError) as raised:
                self.chat()
            self.assertEqual(raised.exception.code, "server")

    def test_les_outils_et_les_etapes_partent_dans_la_requete(self):
        self.respond(200, {"reponse": "ok"})
        payload = {**PAYLOAD, "outils": [{"nom": "periode_disponible", "description": "x"}],
                   "etapes": [{"appels": [{"nom": "periode_disponible", "arguments": {}, "signature": "c2ln"}],
                               "resultats": [{"nom": "periode_disponible", "contenu": {"premiere_date": "2026-01-01"}}]}]}
        self.gateway.chat(self.url, TOKEN, payload)
        self.assertEqual(StubApi.seen[0][3], payload)                                       # tel quel, accents compris

    def test_adresse_avec_barre_finale_et_accents(self):
        self.respond(200, {"reponse": "Café à 2 000 Ar"})
        self.assertEqual(self.gateway.chat(self.url + "/", TOKEN, {**PAYLOAD, "question": "Combien pour le café ?"}).text,
                         "Café à 2 000 Ar")
        self.assertEqual(StubApi.seen[0][3]["question"], "Combien pour le café ?")

    def test_health(self):
        self.respond(200, {"statut": "ok", "modele": "gemini-3", "gemini_configure": True, "jetons_configures": False})
        health = self.gateway.health(self.url)
        self.assertEqual((health.model, health.gemini_configured, health.tokens_configured), ("gemini-3", True, False))
        self.assertEqual(StubApi.seen[0][:2], ("GET", "/health"))
        self.assertNotIn("Authorization", StubApi.seen[0][2])                              # /health n'a pas besoin du jeton

    # ---- erreurs de l'API -----------------------------------------------------------------------------------
    def test_jeton_refuse(self):
        for code in (401, 403):
            error = self.failure(code, {"detail": "Jeton invalide."})
            self.assertEqual(error.code, "auth")
            self.assertIn("réglages", error.message)

    def test_adresse_incorrecte(self):
        self.assertEqual(self.failure(404, {"detail": "Not Found"}).code, "not_found")

    def test_question_refusee_422(self):
        error = self.failure(422, {"detail": "La question a été refusée par les filtres de sécurité."})
        self.assertEqual((error.code, error.message), ("rejected", "La question a été refusée par les filtres de sécurité."))
        error = self.failure(422, {"detail": [{"loc": ["body", "contexte", "budgets", 0, "categorie"], "msg": "trop long"}]})
        self.assertEqual(error.code, "rejected")
        self.assertIn("contexte.budgets.0.categorie", error.message)
        self.assertEqual(self.failure(422, "pas du json").code, "rejected")

    def test_trop_de_questions_429(self):
        error = self.failure(429, {"detail": "Trop de questions"}, {"Retry-After": "17"})
        self.assertEqual((error.code, error.retry_after), ("quota", 17))
        self.assertIn("17 s", error.message)
        self.assertEqual(self.failure(429, {}, {"Retry-After": "bientôt"}).retry_after, 60)    # illisible : 60 s
        self.assertEqual(self.failure(429, {}).retry_after, 60)

    def test_pannes_du_serveur(self):
        self.assertEqual(self.failure(503, {"detail": "Assistant non configuré côté serveur."}).code, "config")
        self.assertEqual(self.failure(504, {"detail": "Gemini n'a pas répondu à temps."}).code, "timeout")
        for code in (500, 502):
            self.assertEqual(self.failure(code, {"detail": "x"}).code, "server")

    def test_autre_refus_client(self):
        self.assertEqual(self.failure(400, {"detail": "Requête bizarre"}).message, "Requête bizarre")
        self.assertIn("erreur 418", self.failure(418, {}).message)

    def test_reponse_inattendue(self):
        for body in ("pas du json", [], {"reponse": ""}, {"reponse": 12}, {"autre": "chose"}):
            self.respond(200, body)
            with self.assertRaises(AssistantError, msg=repr(body)) as raised:
                self.chat()
            self.assertEqual(raised.exception.code, "server")

    def test_les_redirections_ne_sont_jamais_suivies(self):
        """Une redirection pourrait emmener le jeton vers un autre serveur."""
        error = self.failure(302, "", {"Location": "http://127.0.0.1:9/vole-le-jeton"})
        self.assertEqual(error.code, "server")
        self.assertEqual(len(StubApi.seen), 1)

    # ---- réseau ---------------------------------------------------------------------------------------------
    def test_delai_depasse(self):
        self.respond(200, {"reponse": "trop tard"}, delay=1.5)
        with self.assertRaises(AssistantError) as raised:
            self.chat()
        self.assertEqual(raised.exception.code, "timeout")

    def test_assistant_local_arrete(self):
        port = _free_port()
        with self.assertRaises(AssistantError) as raised:
            self.gateway.chat(f"http://127.0.0.1:{port}", TOKEN, PAYLOAD)
        self.assertEqual(raised.exception.code, "unreachable")

    def test_pas_d_internet_pendant_l_appel(self):
        offline = HttpAssistantGateway(connect=_refuse, chat_timeout=2, probe_timeout=0.2)
        with self.assertRaises(AssistantError) as raised:
            offline.chat("https://assistant.example.invalid", TOKEN, PAYLOAD)        # .invalid : jamais résolu
        self.assertEqual(raised.exception.code, "offline")

    def test_internet_ok_mais_assistant_distant_injoignable(self):
        def connect(address, timeout):
            if address[0] == "assistant.example.invalid":
                raise OSError("injoignable")
            return _Socket()                                                         # Internet répond
        online = HttpAssistantGateway(connect=connect, chat_timeout=2, probe_timeout=0.2)
        with self.assertRaises(AssistantError) as raised:
            online.chat("https://assistant.example.invalid", TOKEN, PAYLOAD)
        self.assertEqual(raised.exception.code, "unreachable")


class ProbeTest(unittest.TestCase):
    def gateway(self, reachable):
        """`reachable` : ensemble des hôtes qui répondent."""
        self.calls = []

        def connect(address, timeout):
            self.calls.append(address)
            if address[0] not in reachable:
                raise OSError("pas de réponse")
            return _Socket()
        return HttpAssistantGateway(connect=connect, probe_timeout=0.2)

    def test_api_joignable(self):
        gateway = self.gateway({"assistant.example.com"})
        self.assertEqual(gateway.probe("https://assistant.example.com"), Connectivity.ONLINE)
        self.assertEqual(self.calls, [("assistant.example.com", 443)])                 # inutile de tester Internet

    def test_ports_par_defaut(self):
        gateway = self.gateway({"a.example.com"})
        gateway.probe("http://a.example.com")
        gateway.probe("https://a.example.com:8443")
        self.assertEqual(self.calls, [("a.example.com", 80), ("a.example.com", 8443)])

    def test_internet_fonctionne_mais_pas_l_api(self):
        gateway = self.gateway({"1.1.1.1"})
        self.assertEqual(gateway.probe("https://assistant.example.com"), Connectivity.API_UNREACHABLE)

    def test_internet_se_teste_sur_plusieurs_serveurs(self):
        gateway = self.gateway({"9.9.9.9"})                                            # les deux premiers sont en panne
        self.assertEqual(gateway.probe("https://assistant.example.com"), Connectivity.API_UNREACHABLE)

    def test_pas_d_internet(self):
        gateway = self.gateway(set())
        self.assertEqual(gateway.probe("https://assistant.example.com"), Connectivity.NO_INTERNET)

    def test_api_locale_pas_besoin_d_internet(self):
        gateway = self.gateway(set())
        for url in ("http://127.0.0.1:8000", "http://localhost:8000", "http://192.168.1.20:8000"):
            self.assertEqual(gateway.probe(url), Connectivity.API_UNREACHABLE, url)    # jamais « pas d'Internet »
        self.assertTrue(all(host not in ("1.1.1.1", "8.8.8.8", "9.9.9.9") for host, _port in self.calls))

    def test_adresses_inutilisables(self):
        gateway = self.gateway({"1.1.1.1"})
        for url in ("", "pas une adresse", "https://", "http://exemple.com:port"):
            self.assertIn(gateway.probe(url), (Connectivity.API_UNREACHABLE, Connectivity.NO_INTERNET), url)

    def test_vraie_connexion_locale(self):
        server = QuietServer(("127.0.0.1", 0), StubApi)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            self.assertEqual(HttpAssistantGateway().probe(f"http://127.0.0.1:{server.server_address[1]}"),
                             Connectivity.ONLINE)
        finally:
            server.shutdown()
            server.server_close()
        self.assertEqual(HttpAssistantGateway(probe_timeout=0.3).probe(f"http://127.0.0.1:{_free_port()}"),
                         Connectivity.API_UNREACHABLE)


class NetworkRulesTest(unittest.TestCase):
    def test_adresses_locales(self):
        for local in ("localhost", "LOCALHOST", "127.0.0.1", "127.1.2.3", "::1", "[::1]", "10.1.2.3", "192.168.0.9",
                      "172.16.5.4", "169.254.1.1", "app.localhost"):
            self.assertTrue(is_local_host(local), local)

    def test_adresses_distantes(self):
        for remote in ("", "example.com", "8.8.8.8", "172.32.0.1", "localhost.example.com", "mon-localhost", "1.1.1.1"):
            self.assertFalse(is_local_host(remote), remote)


class SettingsFileTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.store = JsonFileAssistantSettings(self.folder)
        self.path = os.path.join(self.folder, SETTINGS_FILE)

    def test_vide_au_depart(self):
        self.assertEqual(self.store.load(), AssistantSettings())

    def test_enregistrer_puis_relire(self):
        saved = AssistantSettings("https://assistant.example.com", TOKEN, True)
        self.store.save(saved)
        self.assertEqual(JsonFileAssistantSettings(self.folder).load(), saved)
        self.assertEqual(os.listdir(self.folder), [SETTINGS_FILE])                      # pas de fichier temporaire

    def test_on_peut_reenregistrer(self):
        self.store.save(AssistantSettings("https://a.example.com", "1" * 20, False))
        self.store.save(AssistantSettings("https://b.example.com", "2" * 20, True))
        self.assertEqual(self.store.load(), AssistantSettings("https://b.example.com", "2" * 20, True))

    @unittest.skipIf(os.name == "nt", "les droits POSIX n'existent pas sous Windows")
    def test_le_fichier_n_est_lisible_que_par_son_proprietaire(self):
        self.store.save(AssistantSettings("https://assistant.example.com", TOKEN, False))
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o600)

    def test_fichier_illisible_ou_mal_forme(self):
        for content in ("pas du json", "[]", '"texte"', '{"url": 5, "token": null, "send_labels": "oui"}', ""):
            with open(self.path, "w", encoding="utf-8") as f:
                f.write(content)
            self.assertEqual(self.store.load(), AssistantSettings(), content)

    def test_consultation_de_l_historique_activee_par_defaut(self):
        self.assertTrue(AssistantSettings().use_tools)
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump({"url": "https://a.example.com", "token": "abc"}, f)                  # ancien fichier, sans la clé
        self.assertTrue(self.store.load().use_tools)
        self.store.save(AssistantSettings("https://a.example.com", "abc", False, False))
        self.assertEqual(self.store.load(), AssistantSettings("https://a.example.com", "abc", False, False))
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump({"use_tools": "non"}, f)                                              # valeur douteuse : on ne coupe pas
        self.assertTrue(self.store.load().use_tools)

    def test_champs_nettoyes(self):
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump({"url": "  https://a.example.com  ", "token": " abc ", "send_labels": True}, f)
        self.assertEqual(self.store.load(), AssistantSettings("https://a.example.com", "abc", True))

    def test_ecriture_impossible(self):
        broken = JsonFileAssistantSettings(os.path.join(self.folder, "dossier-absent"))
        with self.assertRaises(StorageError):
            broken.save(AssistantSettings("https://a.example.com", TOKEN, False))


class _Socket:
    def close(self):
        pass


def _refuse(address, timeout):
    raise OSError("réseau coupé")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


if __name__ == "__main__":
    unittest.main()
