"""Record every executed step as a runnable Jupyter notebook."""

from __future__ import annotations

import nbformat
from nbformat.v4 import new_code_cell, new_markdown_cell, new_notebook, new_output

from adsci.kernel.bootstrap import PLOTLY_MIME
from adsci.kernel.manager import ImageOutput, Output, PlotlyOutput, TableOutput, TextOutput

PORTABLE_ROW_CAP = 5_000


def _table_text(o: TableOutput) -> str:
    lines = ["\t".join(o.columns)] + ["\t".join("" if v is None else str(v) for v in r) for r in o.rows]
    if o.total_rows > len(o.rows):
        lines.append(f"... ({o.total_rows} rows)")
    return "\n".join(lines)


def _nb_outputs(outputs: list[Output]) -> list:
    nb_out = []
    for i, o in enumerate(outputs, start=1):
        if isinstance(o, TextOutput):
            nb_out.append(new_output("stream", name="stdout", text=o.text))
        elif isinstance(o, TableOutput):
            nb_out.append(new_output("execute_result", data={"text/plain": _table_text(o)}, execution_count=i))
        elif isinstance(o, PlotlyOutput):
            nb_out.append(new_output("display_data", data={PLOTLY_MIME: o.figure, "text/plain": "<Figure>"}))
        elif isinstance(o, ImageOutput):
            nb_out.append(new_output("display_data", data={"image/png": o.png_b64, "text/plain": "<Figure>"}))
    return nb_out


_IMPORTS = (
    "import numpy as np, pandas as pd, plotly.express as px, plotly.graph_objects as go\n"
    "import scipy.stats as stats, statsmodels.api as sm\n"
)

_PORTABLE_SQL = '''\
import io
try:  # Apollo's helpers, when installed; plain display otherwise.
    from adsci.kernel.bootstrap import setup_display, show
    from adsci.analytics import *
    setup_display()
except ImportError:
    from IPython.display import display as show
_EMBEDDED = {}  # (source, query) -> CSV text, filled by the next cell


def sql(query, source="files"):
    """Return the result recorded for this query when the notebook was exported."""
    try:
        return pd.read_csv(io.StringIO(_EMBEDDED[(source, query.strip())]))
    except KeyError:
        raise KeyError(f"No embedded result for this query on {source!r}. A portable notebook only "
                       "carries the results of the SQL steps it recorded.") from None'''


class NotebookRecorder:
    """Accumulates cells. Neither connection credentials nor the session token appear in the file: sources are
    referenced by name, and the live setup cell reads the server address and token from the environment."""

    def __init__(self, session_id: str, base_url: str, token: str, sources: list[str] | None = None,
                 notes: list[str] | None = None, portable: bool = False) -> None:
        self.session_id = session_id
        self.base_url = base_url
        self.token = token  # kept for callers; never written into the notebook
        self.sources = list(sources or [])
        self.notes = list(notes or [])  # comment lines for the setup cell (when snapshots were taken)
        self.portable = portable
        self.embedded: dict[tuple[str, str], str] = {}
        self.cells: list = []

    def add_markdown(self, text: str) -> None:
        self.cells.append(new_markdown_cell(text))

    def add_python(self, code: str, outputs: list[Output]) -> None:
        self.cells.append(new_code_cell(code, outputs=_nb_outputs(outputs)))

    def add_sql(self, query: str, source: str, outputs: list[Output]) -> None:
        code = f"df = sql({query!r}, source={source!r})\ndf"
        self.cells.append(new_code_cell(code, outputs=_nb_outputs(outputs)))

    def embed_result(self, query: str, source: str, csv: str) -> None:
        """Portable mode: carry a query's result in the notebook so ``sql()`` can return it offline."""
        self.embedded[(source, query.strip())] = csv

    def _live_setup(self) -> tuple[str, list]:
        setup = (
            "# Setup: reconnect to the Apollo session that produced this notebook (see the cell above).\n"
            "import os\n"
            "from adsci.kernel.bootstrap import make_sql_client, setup_display, show\n"
            + _IMPORTS
            + "from adsci.analytics import *\n"
            f'sql = make_sql_client(os.environ.get("ADSCI_BASE_URL", {self.base_url!r}),\n'
            f'                      session_id=os.environ.get("ADSCI_SESSION_ID", {self.session_id!r}),\n'
            '                      token=os.environ["ADSCI_TOKEN"])\n'
            "setup_display()"
        )
        if self.notes:
            setup += "\n" + "\n".join(f"# {n}" for n in self.notes)
        how = (
            "**Connecting.** "
            "This notebook queries the Apollo session that produced it. It carries no credentials: before "
            "running it, set `ADSCI_TOKEN` to that session's token (and `ADSCI_BASE_URL` if the server is not "
            f"at `{self.base_url}`), for example `export ADSCI_TOKEN=...` before starting Jupyter. "
            "The token only works while the session is open on that machine. For a copy that runs anywhere, "
            "export the portable notebook instead."
        )
        return how, [new_code_cell(setup)]

    def _portable_setup(self) -> tuple[str, list]:
        setup = "# Setup: this portable notebook runs without Apollo; sql() returns the recorded results.\n"
        setup += _IMPORTS + _PORTABLE_SQL
        if self.notes:
            setup += "\n" + "\n".join(f"# {n}" for n in self.notes)
        data = "# The recorded results, as CSV.\n" + "\n".join(
            f"_EMBEDDED[({source!r}, {query!r})] = {csv!r}" for (source, query), csv in self.embedded.items()
        )
        how = (
            "**Portable notebook.** "
            "Every SQL step's result is embedded below as CSV (at most "
            f"{PORTABLE_ROW_CAP:,} rows each), so this notebook runs without the Apollo server. "
            "Column types are re-read from CSV, so dates arrive as text."
        )
        return how, [new_code_cell(setup), new_code_cell(data)]

    def to_ipynb(self) -> str:
        how, setup = self._portable_setup() if self.portable else self._live_setup()
        nb = new_notebook(
            cells=[
                new_markdown_cell(
                    "# Apollo session\n"
                    f"Data sources: {', '.join(f'`{s}`' for s in self.sources) or 'none'}.\n\n{how}"
                ),
                *setup,
                *self.cells,
            ],
            metadata={
                "kernelspec": {"name": "python3", "display_name": "Python 3", "language": "python"},
                "adsci": {"session_id": self.session_id, "sources": self.sources, "portable": self.portable},
            },
        )
        return nbformat.writes(nb)
