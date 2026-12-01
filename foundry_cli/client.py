"""FoundryClient: every feature's operations on Foundry documents."""

from foundry_cli.connection import Connection
from foundry_cli.documents import Documents


class FoundryClient(Documents):
    def __init__(self, cfg: dict):
        super().__init__(Connection(cfg))
