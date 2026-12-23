"""Batch-scoped invitations. Only hashes are persisted."""

import hashlib
import json
import re
import secrets
import tempfile
import threading
from http.cookies import CookieError, SimpleCookie
from pathlib import Path

from alphabet_collection import signer_ids, valid_id

COOKIE = "__Host-nsl-signer"
TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")


class PhoneAccess:
    def __init__(self, path, collection, role="signer"):
        self.path = path
        self.collection = collection
        self.role = role
        self.lock = threading.Lock()

    @staticmethod
    def digest(token):
        return hashlib.sha256(token.encode("ascii")).hexdigest()

    def read(self):
        return json.loads(self.path.read_text(encoding="utf-8")) if self.path.is_file() else {}

    def write(self, invites):
        self.path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.path.parent, delete=False) as file:
            draft = Path(file.name)
            try:
                json.dump(invites, file)
                file.flush()
                draft.replace(self.path)
            finally:
                draft.unlink(missing_ok=True)

    def copy_assignments(self, source, destination, selected=None):
        with self.lock:
            invites = self.read()
            source_team = invites.get(source, {})
            invites[destination] = {person: digest for person, digest in source_team.items()
                                    if selected is None or person in selected}
            self.write(invites)

    def invite(self, batch, participant, *, revoke=False):
        config = self.collection.config(batch)
        if not config:
            raise ValueError("Create the batch before sharing an access link.")
        if self.role == "signer" and participant not in signer_ids(config):
            raise ValueError("Assign this signer to the batch before sharing an access link.")
        valid_id(participant, f"{self.role.capitalize()} ID")
        token = None if revoke else secrets.token_urlsafe(32)
        with self.lock:
            invites = self.read()
            team = invites.setdefault(batch, {})
            previous = team.get(participant)
            new_digest = self.digest(token) if token else None
            # Linked batches share a credential. Rotate or revoke all grants for that credential.
            linked = [entries for entries in invites.values() if previous and entries.get(participant) == previous]
            for entries in linked or [team]:
                if revoke:
                    entries.pop(participant, None)
                else:
                    entries[participant] = new_digest
            self.write(invites)
        return token

    def assigned(self, batch):
        with self.lock:
            return sorted(self.read().get(batch, {}))

    def principal(self, token):
        if not isinstance(token, str) or not TOKEN.fullmatch(token):
            return None
        digest = self.digest(token)
        with self.lock:
            matches = [(batch, participant) for batch, team in self.read().items()
                       for participant, stored in team.items() if secrets.compare_digest(stored, digest)]
        if not matches:
            return None
        batch, participant = matches[0]
        return batch, participant, [assigned for assigned, code in matches if code == participant]

    @staticmethod
    def token_from_cookie(header):
        jar = SimpleCookie()
        try:
            jar.load(header or "")
        except CookieError:
            return None
        item = jar.get(COOKIE)
        return item.value if item else None

    @staticmethod
    def cookie(token):
        return f"{COOKIE}={token}; Path=/; Secure; HttpOnly; SameSite=Strict; Max-Age={12*60*60 if token else 0}"
