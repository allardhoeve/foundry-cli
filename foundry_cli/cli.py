"""The click command tree."""

import click

from foundry_cli import actor, compendium, hexmap, journal

_COMMAND_TREE = """\
  actor list  [--full]
  actor show  [--name NAME]

  compendium get UUID

  journal list    [--full]
  journal upsert  --title NAME  [--folder FOLDER]  [--players LEVEL | --public]
  journal delete  --title NAME

  journal category list    --journal NAME  [--full]
  journal category upsert  --journal NAME  --name NAME
  journal category delete  --journal NAME  --name NAME

  journal page list    --journal NAME  [--full]
  journal page upsert  --journal NAME  --title NAME
                       [--content HTML | --content-file PATH]
                       [--category NAME | --no-category]  [--level 1-6]
                       [--players LEVEL | --public]
                       [--before TITLE | --after TITLE]
                       [--rename NEW]
  journal page show    --journal NAME  --title NAME  [--full]
  journal page reorder --journal NAME  --title NAME [--title NAME ...]
  journal page delete  --journal NAME  --title NAME

  hexmap init      --scene NAME  --size COLSxROWS  [--shifted even|odd]
  hexmap calibrate --scene NAME  [--label-pos top|center|bottom]
  hexmap numbers   --scene NAME  [--remove]
  hexmap finish    --scene NAME
  hexmap fog       --scene NAME  [--token NAME]  [--range 0|1]
  hexmap label     HEX [TEXT]  --scene NAME  [--public | --hidden]  [--pos POS]
  hexmap unlabel   HEX  --scene NAME
  hexmap list      --scene NAME

  Output is JSON when piped (agents, MCP) and a table in a terminal; --format
  or FOUNDRY_FORMAT overrides.
  Every write command takes --dry-run: print what would change, write nothing.
  Upserts change only the options given; the rest stays as it is.
  A NAME, TITLE or FOLDER may also be the document's id. A name that several
  documents have fails with their ids; give the id instead.
"""


class _VerbatimEpilog(click.Group):
    def format_epilog(self, ctx, formatter):
        if self.epilog:
            formatter.write_paragraph()
            formatter.write("Commands:\n")
            formatter.write(self.epilog)


@click.group(cls=_VerbatimEpilog, epilog=_COMMAND_TREE)
def cli():
    """Foundry VTT CLI — manage world content via Socket.io."""


cli.add_command(actor.group)
cli.add_command(compendium.group)
cli.add_command(journal.group)
cli.add_command(hexmap.group)
