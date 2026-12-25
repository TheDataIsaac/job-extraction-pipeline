"""Tables and charts about the freelance market, built from the extractions."""

import json
from collections import Counter
from pathlib import Path

import matplotlib

matplotlib.use("Agg")  # draw to files, no window
import matplotlib.pyplot as plt
import pandas as pd


def load(postings_file: Path, extractions_file: Path) -> pd.DataFrame:
    with postings_file.open(encoding="utf-8") as file:
        postings = pd.DataFrame([json.loads(line) for line in file if line.strip()])
    # Deduplicate by posting id, keeping the latest saved extraction if a file has repeats.
    rows_by_id: dict[str, dict] = {}
    with extractions_file.open(encoding="utf-8") as file:
        for line in file:
            if not line.strip():
                continue
            record = json.loads(line)
            rows_by_id[record["id"]] = {
                "id": record["id"],
                "problems": record["problems"],
                **record["data"],
            }
    rows = pd.DataFrame(rows_by_id.values())
    if postings.empty or rows.empty:
        return pd.DataFrame()
    postings = postings.drop_duplicates(subset=["id"], keep="last")
    return postings.merge(rows, on="id")


def table(df: pd.DataFrame) -> str:
    if df.empty:
        return "_No data._"
    return df.to_markdown() if hasattr(df, "to_markdown") else df.to_string()


def bar_chart(counts: pd.Series, title: str, path: Path) -> bool:
    if counts.empty:
        return False
    fig, ax = plt.subplots(figsize=(8, 4.5))
    counts.sort_values().plot.barh(ax=ax, color="#2b6cb0")
    ax.set_title(title)
    ax.set_xlabel("Postings")
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)
    return True


def run(postings_file: Path, extractions_file: Path, out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    df = load(postings_file, extractions_file)
    n = len(df)

    if df.empty:
        passed = 0.0
        problem_counts: Counter[str] = Counter()
        verified = df
    else:
        passed = float((df["problems"].str.len() == 0).mean())
        problem_counts = Counter(p for problems in df["problems"] for p in problems)
        # Market tables use only extractions that passed every check.
        verified = df[df["problems"].str.len() == 0]

    if verified.empty:
        budget_rate = 0.0
        types = pd.Series(dtype=int)
        top_tools = pd.Series(dtype=int)
        experience = pd.DataFrame()
        flags: Counter[str] = Counter()
        by_type = pd.DataFrame()
        country_mix = pd.DataFrame()
    else:
        budget_rate = float(verified["stated_budget"].notna().mean())
        types = verified["project_type"].value_counts()
        tools = Counter(
            tool
            for items in verified["tools"]
            for tool in {t.lower().strip() for t in items if t and t.strip()}
        )
        top_tools = pd.Series(dict(tools.most_common(15)), dtype=int)

        experience = pd.crosstab(
            verified["project_type"], verified["experience_level"], normalize="index"
        ).round(2)
        flags = Counter(f for items in verified["red_flags"] for f in items)
        by_type = (
            verified.groupby("project_type")
            .agg(
                postings=("id", "count"),
                urgent=("is_urgent", "mean"),
                ongoing=("is_ongoing", "mean"),
                median_days=("timeline_days", "median"),
            )
            .round(2)
        )

        top_countries = verified["country"].value_counts().head(8).index
        country_subset = verified[verified["country"].isin(top_countries)]
        country_mix = (
            pd.crosstab(
                country_subset["country"], country_subset["project_type"], normalize="index"
            ).round(2)
            if not country_subset.empty
            else pd.DataFrame()
        )

    wrote_types_chart = bar_chart(
        types, "What freelance clients ask for", out_dir / "project_types.png"
    )
    wrote_tools_chart = bar_chart(top_tools, "Most requested tools", out_dir / "top_tools.png")

    lines = [
        "# Freelance job postings, extracted",
        "",
        f"{n} postings processed ({len(verified)} verified; market tables below use verified postings only).",
        "",
        "## How reliable is the extraction?",
        "",
        f"- {passed:.1%} of postings passed every check (quotes found in the text, numbers present).",
        f"- Problems found: {dict(problem_counts) or 'none'}.",
        f"- A budget was written in the text for {budget_rate:.1%} of verified postings. A model that invents values would report far more.",
        "",
        "## Project types",
        "",
        table(types.rename("postings").to_frame()),
        "",
        "## Most requested tools",
        "",
        table(top_tools.rename("postings").to_frame()),
        "",
        "## Experience level asked for, by project type (share of postings)",
        "",
        table(experience),
        "",
        "## Urgency, ongoing work and timeline, by project type",
        "",
        table(by_type),
        "",
        "## Red flags (count)",
        "",
        table(pd.Series(flags, name="postings", dtype=int).to_frame()),
        "",
        "## Project mix in the 8 biggest client countries (share of postings)",
        "",
        table(country_mix),
    ]
    if wrote_types_chart:
        lines.extend(["", "![Project types](project_types.png)"])
    if wrote_tools_chart:
        lines.extend(["", "![Top tools](top_tools.png)"])
    (out_dir / "summary.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"Wrote {out_dir / 'summary.md'}")
