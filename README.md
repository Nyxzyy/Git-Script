# Git Commit Code Quality & Effort Analysis Tool

An automated tool to analyze Git commits and estimate development effort, code quality, and AI leverage. It fetches recent commits and diffs, queries an LLM via the OpenRouter API (averaging metrics across multiple parallel runs for accuracy), and outputs beautiful reports in PDF, HTML, and Markdown formats.

## 🚀 Features

- **Automated Commit Retrieval:** Automatically fetches commit logs and file diffs from a target Git repository.
- **AI-Powered Analysis:** Integrates with OpenRouter API (defaults to `nvidia/nemotron-3-nano-30b-a3b:free`) to assess:
  - Overall code quality score (out of 10)
  - Estimated traditional development hours
  - AI-optimistic, realistic, and pessimistic effort estimates
  - AI leverage and productivity gains (speedup multiplier)
- **Multi-Run Aggregation:** Performs parallel API runs to average metrics, ensuring robust and accurate estimates.
- **Rich Reports:** Generates three export options:
  - 📝 **Markdown (`report.md`):** Ideal for quick reference or git viewing.
  - 🎨 **HTML (`report.html`):** A premium web report featuring custom styles, Outfit typography, and interactive responsive layout.
  - 📄 **PDF (`report.pdf`):** A clean, print-friendly PDF with formatted data tables.

---

## 🛠️ Installation & Setup

### 1. Prerequisites
- Python 3.8+
- Git installed and configured in your system path

### 2. Install Dependencies
Install the required Python packages:
```bash
pip install requests python-dotenv markdown fpdf2
```

### 3. API Key Configuration
Create a `.env` file in the root directory and add your OpenRouter API key:
```env
API_KEY=your_openrouter_api_key_here
```

---

## 💻 Usage

Run the analysis script directly using Python:

```bash
python analyze_commits.py [options]
```

### Options:
- `--days <int>`: Number of days back to look for commits (default: `7`).
- `--repo <path>`: Path to the target local Git repository to analyze (default: `.`).
- `--out-dir <path>`: Directory where the generated reports will be saved (default: `.`).
- `--runs <int>`: Number of parallel AI model queries to aggregate for metrics accuracy (default: `2`).

### Example:
Analyze the commits from the last 14 days in the current directory and save the reports in a `./output` folder:
```bash
python analyze_commits.py --days 14 --out-dir ./output --runs 3
```

---

## 📄 Output Reports

The script generates three formats under the specified output directory:
- **`report.md`**: Text summary ratings and full breakdown.
- **`report.html`**: Interactive, responsive premium HTML page with animated elements.
- **`report.pdf`**: Multi-page document with auto-wrapped tables containing structural details.
