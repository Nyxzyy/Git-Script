#!/usr/bin/env python3
import os
import re
import sys
import argparse
import subprocess
from datetime import datetime, timedelta
import requests
from dotenv import load_dotenv
import markdown
from fpdf import FPDF
from fpdf.enums import XPos, YPos

# Load environment variables
load_dotenv()

# Attempt to get OpenRouter API Key
API_KEY = os.environ.get("API_KEY")

# OpenRouter Configuration
OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
MODEL_NAME = "nvidia/nemotron-3-nano-30b-a3b:free"

def run_git_command(args, repo_path):
    """Helper to run a git command in the target repository path."""
    try:
        result = subprocess.run(
            ["git"] + args,
            cwd=repo_path,
            capture_output=True,
            text=True,
            check=True,
            encoding='utf-8',
            errors='ignore'
        )
        return result.stdout.strip()
    except subprocess.CalledProcessError as e:
        print(f"Error running git command 'git {' '.join(args)}': {e.stderr}", file=sys.stderr)
        return None
    except FileNotFoundError:
        print("Error: 'git' command not found. Please ensure Git is installed and in your PATH.", file=sys.stderr)
        sys.exit(1)

def get_commits(repo_path, days):
    """Retrieve commits and their diffs from the past N days."""
    since_date = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")
    print(f"Fetching commits in '{repo_path}' since {since_date}...")
    
    # Check if we are in a git repository
    status = run_git_command(["status"], repo_path)
    if status is None:
        print("Error: Target path is not a Git repository.", file=sys.stderr)
        return []

    # Get log format: hash | author | date | subject
    log_output = run_git_command(
        ["log", f"--since={since_date}", "--pretty=format:%H|%an|%ad|%s"],
        repo_path
    )
    
    if not log_output:
        return []
    
    commits = []
    lines = log_output.split("\n")
    for line in lines:
        if not line.strip():
            continue
        parts = line.split("|", 3)
        if len(parts) < 4:
            continue
        commit_hash, author, date, subject = parts
        
        # Get diff for this commit
        diff_output = run_git_command(["show", commit_hash], repo_path)
        
        # Parse diff summary to avoid sending massive payloads
        # We'll truncate diffs if they are extremely long
        diff_summary = ""
        if diff_output:
            # Simple check: if diff is larger than 15000 chars, truncate it
            if len(diff_output) > 15000:
                diff_summary = diff_output[:15000] + "\n\n... [DIFF TRUNCATED due to size] ..."
            else:
                diff_summary = diff_output
                
        commits.append({
            "hash": commit_hash[:8],
            "author": author,
            "date": date,
            "subject": subject,
            "diff": diff_summary
        })
        
    return commits

def sanitize_for_pdf(text):
    """Sanitize Unicode characters that aren't supported by standard Helvetica PDF font."""
    replacements = {
        '\u2018': "'", '\u2019': "'",
        '\u201c': '"', '\u201d': '"',
        '\u2013': '-', '\u2014': '-',
        '\u2022': '*', '\u2026': '...',
        '\u00a0': ' ', '\u200b': '',
        '\u2713': '[CHECK]', '\u2714': '[CHECK]',
        '\u2717': '[X]', '\u2718': '[X]',
        '\u26a0': '[WARNING]'
    }
    for k, v in replacements.items():
        text = text.replace(k, v)
    
    # Remove emoji characters
    text = re.sub(r'[\U00010000-\U0010ffff]', '', text)
    
    # Convert to latin-1 encoding, ignoring unmappable characters
    return text.encode('latin-1', 'ignore').decode('latin-1')

def generate_pdf_report(markdown_content, output_path):
    """Generate a clean PDF report from markdown content using FPDF2."""
    print("Generating PDF report...")
    
    # Convert markdown to basic HTML for FPDF2's write_html
    raw_html = markdown.markdown(markdown_content)
    
    # Basic clean up of HTML tags for FPDF2
    # Replace blockquotes with simple italic paragraphs
    raw_html = re.sub(r'<blockquote>(.*?)</blockquote>', r'<p><i>\1</i></p>', raw_html, flags=re.DOTALL)
    # Replace syntax highlighted code blocks with simple pre
    raw_html = re.sub(r'<pre><code[^>]*>(.*?)</code></pre>', r'<pre>\1</pre>', raw_html, flags=re.DOTALL)
    
    # Sanitize non-latin-1 characters
    pdf_html = sanitize_for_pdf(raw_html)
    
    class PDF(FPDF):
        def header(self):
            self.set_font('helvetica', 'B', 15)
            self.cell(0, 10, 'Git Commit Code Quality & Effort Analysis', border=0, new_x=XPos.LMARGIN, new_y=YPos.NEXT, align='C')
            self.set_draw_color(6, 182, 212) # cyan line
            self.set_line_width(0.5)
            self.line(10, 20, 200, 20)
            self.ln(10)

        def footer(self):
            self.set_y(-15)
            self.set_font('helvetica', 'I', 8)
            self.set_text_color(128, 128, 128)
            self.cell(0, 10, f'Page {self.page_no()}/{{nb}}', align='C')

    pdf = PDF()
    pdf.alias_nb_pages()
    pdf.add_page()
    pdf.set_font("helvetica", size=11)
    pdf.set_text_color(30, 41, 59) # dark slate text
    
    # Write HTML contents into the PDF
    try:
        pdf.write_html(pdf_html)
    except Exception as e:
        print(f"Warning: PDF write_html encountered an issue: {e}. Retrying with plain text write.", file=sys.stderr)
        # Fallback: Just write standard text if HTML parsing failed
        pdf.clear()
        pdf.add_page()
        pdf.set_font("helvetica", size=10)
        plain_text = sanitize_for_pdf(markdown_content)
        pdf.write(5, plain_text)
        
    pdf.output(output_path)
    print(f"PDF report successfully saved to {output_path}")

def generate_html_report(markdown_content, output_path):
    """Generate a premium-designed responsive HTML report from markdown content."""
    print("Generating HTML report...")
    
    # Try to extract the score and hours to render them in a hero card at the top
    quality_score = "N/A"
    ai_hours = "N/A"
    trad_hours = "N/A"
    
    score_match = re.search(r'Overall Code Quality Score:.*?\b([0-9]+(?:\.[0-9]+)?\s*/\s*10)', markdown_content, re.IGNORECASE)
    if score_match:
        quality_score = score_match.group(1).strip()
        
    ai_hours_match = re.search(r'Total Development Effort \(AI-Assisted\):.*?\b([0-9]+(?:\.[0-9]+)?\s*Hours?)', markdown_content, re.IGNORECASE)
    if ai_hours_match:
        ai_hours = ai_hours_match.group(1).strip()
        
    trad_hours_match = re.search(r'Estimated Traditional Hours:.*?\b([0-9]+(?:\.[0-9]+)?\s*Hours?)', markdown_content, re.IGNORECASE)
    if trad_hours_match:
        trad_hours = trad_hours_match.group(1).strip()
        
    # Replace symbols/spaces to prevent rendering weird issues
    replacements = {
        '\u202f': ' ', '\u200f': '', '\u200e': '', '\xa0': ' ',
        '\u2013': '-', '\u2014': '-', '≈': '~', ' ': ' '
    }
    for k, v in replacements.items():
        quality_score = quality_score.replace(k, v)
        ai_hours = ai_hours.replace(k, v)
        trad_hours = trad_hours.replace(k, v)
        
    # Calculate efficiency multiplier dynamically
    multiplier_str = "N/A"
    try:
        ai_num = float(re.search(r'([0-9]+(?:\.[0-9]+)?)', ai_hours).group(1))
        trad_num = float(re.search(r'([0-9]+(?:\.[0-9]+)?)', trad_hours).group(1))
        if ai_num > 0:
            mult = trad_num / ai_num
            multiplier_str = f"{mult:.1f}x Speedup"
    except Exception:
        pass
        
    # Clean the markdown by removing the Summary Ratings block from main body to avoid redundancy
    cleaned_markdown = markdown_content
    cleaned_markdown = re.sub(r'## 📌 Summary Ratings.*?(?=\n#|\n##|\n1\.)', '', cleaned_markdown, flags=re.DOTALL)
    
    body_html = markdown.markdown(cleaned_markdown, extensions=['extra', 'codehilite'])
    
    # Modern Glassmorphic / Sleek Dark Mode Template
    html_template = f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Git Commit Code Quality & Effort Analysis</title>
    <link href="https://fonts.googleapis.com/css2?family=Inter:wght@300;400;500;600;700&family=Fira+Code:wght@400;500&display=swap" rel="stylesheet">
    <style>
        :root {{
            --bg-color: #0b0f19;
            --card-bg: rgba(30, 41, 59, 0.45);
            --border-color: rgba(255, 255, 255, 0.08);
            --text-main: #f8fafc;
            --text-muted: #94a3b8;
            --accent-primary: #06b6d4; /* Cyan */
            --accent-secondary: #10b981; /* Emerald */
            --accent-glow: rgba(6, 182, 212, 0.15);
        }}
        
        * {{
            box-sizing: border-box;
            margin: 0;
            padding: 0;
        }}
        
        body {{
            font-family: 'Inter', sans-serif;
            background-color: var(--bg-color);
            color: var(--text-main);
            line-height: 1.6;
            padding: 2rem 1rem;
            background-image: 
                radial-gradient(at 0% 0%, rgba(6, 182, 212, 0.1) 0px, transparent 50%),
                radial-gradient(at 100% 100%, rgba(16, 185, 129, 0.08) 0px, transparent 50%);
            background-attachment: fixed;
        }}
        
        .container {{
            max-width: 950px;
            margin: 0 auto;
        }}
        
        header {{
            text-align: center;
            margin-bottom: 2.5rem;
            position: relative;
        }}
        
        h1 {{
            font-size: 2.5rem;
            font-weight: 700;
            background: linear-gradient(135deg, #06b6d4 0%, #10b981 100%);
            -webkit-background-clip: text;
            -webkit-text-fill-color: transparent;
            margin-bottom: 0.5rem;
            letter-spacing: -0.025em;
        }}
        
        .meta-tag {{
            display: inline-block;
            padding: 0.25rem 0.75rem;
            border-radius: 9999px;
            background-color: rgba(6, 182, 212, 0.1);
            color: var(--accent-primary);
            font-size: 0.85rem;
            font-weight: 500;
            border: 1px solid rgba(6, 182, 212, 0.2);
            margin-top: 0.5rem;
        }}
        
        /* Dashboard Layout */
        .metrics-grid {{
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
            gap: 1.25rem;
            margin-bottom: 2.5rem;
        }}
        
        .metric-card {{
            background: rgba(15, 23, 42, 0.5);
            backdrop-filter: blur(8px);
            -webkit-backdrop-filter: blur(8px);
            border: 1px solid var(--border-color);
            border-radius: 12px;
            padding: 1.25rem;
            text-align: center;
            position: relative;
            overflow: hidden;
            box-shadow: 0 4px 20px rgba(0, 0, 0, 0.2);
            transition: transform 0.2s ease, border-color 0.2s ease;
        }}
        
        .metric-card:hover {{
            transform: translateY(-2px);
            border-color: rgba(6, 182, 212, 0.3);
        }}
        
        .metric-card::before {{
            content: '';
            position: absolute;
            top: 0;
            left: 0;
            width: 100%;
            height: 4px;
        }}
        
        .metric-card.quality::before {{
            background: linear-gradient(90deg, var(--accent-primary), var(--accent-secondary));
        }}
        
        .metric-card.ai-hours::before {{
            background: linear-gradient(90deg, #ec4899, #8b5cf6);
        }}
        
        .metric-card.trad-hours::before {{
            background: linear-gradient(90deg, #f59e0b, #f97316);
        }}
        
        .metric-card.multiplier::before {{
            background: linear-gradient(90deg, #10b981, #3b82f6);
        }}
        
        .metric-label {{
            display: block;
            font-size: 0.75rem;
            font-weight: 600;
            text-transform: uppercase;
            letter-spacing: 0.05em;
            color: var(--text-muted);
            margin-bottom: 0.5rem;
        }}
        
        .metric-value {{
            display: block;
            font-size: 1.8rem;
            font-weight: 700;
            line-height: 1.2;
            margin-bottom: 0.4rem;
        }}
        
        .metric-card.quality .metric-value {{
            background: linear-gradient(135deg, #06b6d4 0%, #10b981 100%);
            -webkit-background-clip: text;
            -webkit-text-fill-color: transparent;
        }}
        
        .metric-card.ai-hours .metric-value {{
            background: linear-gradient(135deg, #ec4899 0%, #a855f7 100%);
            -webkit-background-clip: text;
            -webkit-text-fill-color: transparent;
        }}
        
        .metric-card.trad-hours .metric-value {{
            background: linear-gradient(135deg, #f59e0b 0%, #f97316 100%);
            -webkit-background-clip: text;
            -webkit-text-fill-color: transparent;
        }}
        
        .metric-card.multiplier .metric-value {{
            background: linear-gradient(135deg, #10b981 0%, #3b82f6 100%);
            -webkit-background-clip: text;
            -webkit-text-fill-color: transparent;
        }}
        
        .metric-desc {{
            font-size: 0.7rem;
            color: var(--text-muted);
            line-height: 1.3;
        }}
        
        .report-card {{
            background: var(--card-bg);
            backdrop-filter: blur(16px);
            -webkit-backdrop-filter: blur(16px);
            border: 1px solid var(--border-color);
            border-radius: 16px;
            padding: 2.5rem;
            box-shadow: 0 10px 30px -10px rgba(0, 0, 0, 0.5), 
                        0 1px 3px rgba(255, 255, 255, 0.05) inset;
        }}
        
        /* Markdown Element Styling */
        h2 {{
            font-size: 1.6rem;
            font-weight: 600;
            color: var(--text-main);
            margin-top: 2rem;
            margin-bottom: 1rem;
            border-left: 4px solid var(--accent-primary);
            padding-left: 0.75rem;
            letter-spacing: -0.01em;
        }}
        
        h3 {{
            font-size: 1.25rem;
            font-weight: 600;
            color: var(--text-main);
            margin-top: 1.5rem;
            margin-bottom: 0.75rem;
        }}
        
        p {{
            color: var(--text-muted);
            margin-bottom: 1.25rem;
            font-size: 1.05rem;
        }}
        
        ul, ol {{
            margin-left: 1.5rem;
            margin-bottom: 1.25rem;
            color: var(--text-muted);
        }}
        
        li {{
            margin-bottom: 0.5rem;
            font-size: 1.05rem;
        }}
        
        code {{
            font-family: 'Fira Code', monospace;
            background-color: rgba(255, 255, 255, 0.06);
            padding: 0.2rem 0.4rem;
            border-radius: 4px;
            font-size: 0.9em;
            color: #ec4899; /* Pink accent for inline code */
        }}
        
        pre {{
            background-color: #090d16;
            border: 1px solid var(--border-color);
            border-radius: 8px;
            padding: 1.25rem;
            overflow-x: auto;
            margin-bottom: 1.5rem;
            box-shadow: 0 4px 12px rgba(0,0,0,0.3);
        }}
        
        pre code {{
            background-color: transparent;
            padding: 0;
            color: #38bdf8; /* Light blue code */
            font-size: 0.95em;
        }}
        
        blockquote {{
            border-left: 4px solid var(--accent-secondary);
            background-color: rgba(16, 185, 129, 0.05);
            padding: 1rem 1.5rem;
            margin-bottom: 1.5rem;
            border-radius: 0 8px 8px 0;
            font-style: italic;
        }}
        
        blockquote p {{
            color: var(--text-main);
            margin-bottom: 0;
        }}
        
        table {{
            width: 100%;
            border-collapse: collapse;
            margin-bottom: 1.5rem;
            font-size: 0.95rem;
        }}
        
        th, td {{
            padding: 0.75rem 1rem;
            text-align: left;
            border-bottom: 1px solid var(--border-color);
        }}
        
        th {{
            background-color: rgba(255, 255, 255, 0.04);
            color: var(--text-main);
            font-weight: 600;
        }}
        
        td {{
            color: var(--text-muted);
        }}
        
        tr:hover td {{
            color: var(--text-main);
            background-color: rgba(255, 255, 255, 0.01);
        }}
        
        hr {{
            border: 0;
            height: 1px;
            background: linear-gradient(to right, var(--border-color), transparent);
            margin: 2rem 0;
        }}
        
        /* Custom highlight classes if any */
        .highlight {{
            color: var(--accent-primary);
            font-weight: 600;
        }}
        
        /* Subtle interactive transitions */
        .report-card:hover {{
            box-shadow: 0 15px 35px -5px rgba(6, 182, 212, 0.08),
                        0 0 1px rgba(255, 255, 255, 0.1) inset;
            border-color: rgba(6, 182, 212, 0.2);
            transition: all 0.3s ease;
        }}
        
        footer.report-footer {{
            text-align: center;
            margin-top: 3rem;
            color: var(--text-muted);
            font-size: 0.85rem;
        }}
    </style>
</head>
<body>
    <div class="container">
        <header>
            <h1>Code Quality & Effort Analysis</h1>
            <div class="meta-tag">Generated on {datetime.now().strftime("%Y-%m-%d %H:%M")}</div>
        </header>
        
        <div class="metrics-grid">
            <div class="metric-card quality">
                <span class="metric-label">Code Quality Score</span>
                <span class="metric-value">{quality_score}</span>
                <span class="metric-desc">Readability, design modularity, and bug risk.</span>
            </div>
            <div class="metric-card ai-hours">
                <span class="metric-label">AI-Assisted Hours</span>
                <span class="metric-value">{ai_hours}</span>
                <span class="metric-desc">Actual effort with AI workflow speedup.</span>
            </div>
            <div class="metric-card trad-hours">
                <span class="metric-label">Traditional Hours</span>
                <span class="metric-value">{trad_hours}</span>
                <span class="metric-desc">Estimated time required manually.</span>
            </div>
            <div class="metric-card multiplier">
                <span class="metric-label">AI Leverage Gain</span>
                <span class="metric-value">{multiplier_str}</span>
                <span class="metric-desc">Productivity increase from using AI.</span>
            </div>
        </div>
        
        <main class="report-card">
            {body_html}
        </main>
        
        <footer class="report-footer">
            <p>Generated by Git Commit Analyzer. Model: nvidia/nemotron-3-nano-30b-a3b:free</p>
        </footer>
    </div>
</body>
</html>
"""
    with open(output_path, "w", encoding="utf-8") as f:
        f.write(html_template)
    print(f"HTML report successfully saved to {output_path}")

def call_openrouter_api(api_key, system_prompt, user_prompt):
    """Make the API call to OpenRouter with the specified model and prompt."""
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "HTTP-Referer": "https://github.com/google-deepmind/antigravity",
        "X-Title": "Antigravity Code Analyzer"
    }
    
    payload = {
        "model": MODEL_NAME,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt}
        ]
    }
    
    print(f"Sending requests to OpenRouter ({MODEL_NAME}). Please wait...")
    try:
        response = requests.post(OPENROUTER_URL, json=payload, headers=headers, timeout=90)
        response.raise_for_status()
        resp_json = response.json()
        
        if "choices" in resp_json and len(resp_json["choices"]) > 0:
            return resp_json["choices"][0]["message"]["content"]
        else:
            print("Error: Invalid response structure from OpenRouter API.", file=sys.stderr)
            print(resp_json, file=sys.stderr)
            sys.exit(1)
            
    except requests.exceptions.RequestException as e:
        print(f"HTTP request error: {e}", file=sys.stderr)
        if hasattr(e, 'response') and e.response is not None:
            print(f"API Error details: {e.response.text}", file=sys.stderr)
        sys.exit(1)

def construct_prompts(commits, days):
    """Build the system and user prompts for commit analysis."""
    system_prompt = (
        "You are an expert software engineer, tech lead, and development estimator.\n"
        "Your task is to analyze git commit diffs from the past week and produce a comprehensive code quality and development effort estimation report.\n"
        "You must be highly analytical, objective, and detailed in your breakdown. Avoid generic praise; focus on code patterns, complexity, potential bugs, and architectural choices.\n"
        "For the time estimation:\n"
        "- Carefully evaluate the complexity of the diffs (e.g. simple refactoring vs. complex logic changes).\n"
        "- Look at the volume of changes (lines added vs. lines deleted vs. lines modified).\n"
        "- **Calibrate for an AI-Assisted workflow**: Assume the developer used state-of-the-art AI coding tools (e.g., Gemini, Copilot) for assistance. Evaluate how this speeded up creation (e.g. boilerplate, boilerplate configs) but also where it introduced debugging/prompting overhead.\n"
        "- Provide a comparison of estimated **Traditional Hours** (manual writing) vs. **AI-Assisted Hours** (actual time taken with AI leverage) for each commit, and explain the productivity multiplier.\n"
        "- State your assumptions clearly.\n"
        "Provide the final output in Markdown format."
    )
    
    # Format the commit information
    commits_text = ""
    for i, commit in enumerate(commits, 1):
        commits_text += f"--- COMMIT #{i} ---\n"
        commits_text += f"Hash: {commit['hash']}\n"
        commits_text += f"Author: {commit['author']}\n"
        commits_text += f"Date: {commit['date']}\n"
        commits_text += f"Subject: {commit['subject']}\n"
        commits_text += f"Diff Content:\n{commit['diff']}\n\n"
        
    user_prompt = (
        f"Here are the git commits and code diffs from the past {days} days:\n\n"
        f"{commits_text}\n"
        "Please perform the following analysis based on the commit data above:\n\n"
        "At the very beginning of your response, before any other sections, please include a key metrics summary card format:\n"
        "### 📌 Summary Ratings\n"
        "- **Overall Code Quality Score:** [Score]/10 (e.g., 7.5/10)\n"
        "- **Total Development Effort (AI-Assisted):** [Hours] Hours (e.g., 5.5 Hours)\n"
        "- **Estimated Traditional Hours:** [Hours] Hours (e.g., 10.0 Hours)\n\n"
        "Then proceed with the detailed sections:\n\n"
        "1. **Overview & Summary**: Briefly summarize the scope of changes, the frequency of commits, and the overall trajectory of development.\n\n"
        "2. **Code Quality Analysis**:\n"
        "   - Assess readability, design patterns, modularity, and structure.\n"
        "   - Identify any potential bugs, edge cases, performance concerns, or security risks.\n"
        "   - Rate the overall code quality on a scale of 1-10 with reasoning.\n\n"
        "3. **Development Effort & Hours Estimate (AI vs. Traditional)**:\n"
        "   - Estimate both the Traditional Hours and AI-Assisted Hours spent on each commit individually (explain why, factoring in how AI helped accelerate boilerplate, styling, etc., or introduced debugging/review cycles).\n"
        "   - Estimate the total hours for both. Explain the overall efficiency multiplier (Traditional Hours / AI-Assisted Hours).\n"
        "   - Break down the AI-assisted estimation into: Logic implementation, Refactoring/Cleanup, Setup/Configuration, and Debugging/Testing.\n\n"
        "4. **Recommendations**: Concrete, actionable suggestions for improving code quality, testing, or architectural design based on the commits.\n"
    )
    
    return system_prompt, user_prompt

def print_console_summary(analysis_text):
    """Helper to extract ratings using regex and display a pretty console summary."""
    print("\n" + "=" * 50)
    print("             COMMIT ANALYSIS SUMMARY             ")
    print("=" * 50)
    
    # Extract Overall Code Quality Score
    quality_score = "Not found"
    score_match = re.search(r'(?:Quality Score|Code Quality|Score).*?([0-9]+(?:\.[0-9]+)?\s*/\s*10)', analysis_text, re.IGNORECASE)
    if not score_match:
        # Fallback to general rating pattern
        score_match = re.search(r'([0-9]+(?:\.[0-9]+)?\s*/\s*10)', analysis_text)
    if score_match:
        quality_score = score_match.group(1).strip()
            
    # Extract AI-Assisted Hours
    ai_hours = "Not found"
    ai_hours_match = re.search(r'(?:AI-Assisted|Total Development Effort).*?([0-9]+(?:\.[0-9]+)?\s*Hours?)', analysis_text, re.IGNORECASE)
    if ai_hours_match:
        ai_hours = ai_hours_match.group(1).strip()
        
    # Extract Traditional Hours
    trad_hours = "Not found"
    trad_hours_match = re.search(r'(?:Traditional Hours).*?([0-9]+(?:\.[0-9]+)?\s*Hours?)', analysis_text, re.IGNORECASE)
    if trad_hours_match:
        trad_hours = trad_hours_match.group(1).strip()
        
    # Replace symbols/spaces to prevent console print encoding errors in Windows terminal (cp1252)
    replacements = {
        '\u202f': ' ', '\u200f': '', '\u200e': '', '\xa0': ' ',
        '\u2013': '-', '\u2014': '-', '≈': '~', ' ': ' '
    }
    for k, v in replacements.items():
        quality_score = quality_score.replace(k, v)
        ai_hours = ai_hours.replace(k, v)
        trad_hours = trad_hours.replace(k, v)
            
    print(f"Code Quality Score:       {quality_score}")
    print(f"AI-Assisted Effort:       {ai_hours}")
    print(f"Traditional Man-Hours:    {trad_hours}")
    print("=" * 50 + "\n")


def main():
    parser = argparse.ArgumentParser(description="Analyze recent Git commits using OpenRouter API.")
    parser.add_argument("--days", type=int, default=7, help="Number of days back to look for commits.")
    parser.add_argument("--repo", type=str, default=".", help="Path to the local Git repository.")
    parser.add_argument("--out-dir", type=str, default=".", help="Directory where reports should be saved.")
    
    args = parser.parse_args()
    
    if not API_KEY:
        print("Error: API_KEY environment variable is not set. Please set it in the .env file.", file=sys.stderr)
        sys.exit(1)
        
    commits = get_commits(args.repo, args.days)
    
    if not commits:
        print(f"No commits found in the last {args.days} days in repo '{args.repo}'.")
        print("Please verify the repository path or ensure you have made commits recently.")
        sys.exit(0)
        
    print(f"Found {len(commits)} commits to analyze.")
    
    # Construct prompts
    system_prompt, user_prompt = construct_prompts(commits, args.days)
    
    # Make API call
    analysis_text = call_openrouter_api(API_KEY, system_prompt, user_prompt)
    
    # Define file paths
    os.makedirs(args.out_dir, exist_ok=True)
    md_path = os.path.join(args.out_dir, "report.md")
    html_path = os.path.join(args.out_dir, "report.html")
    pdf_path = os.path.join(args.out_dir, "report.pdf")
    
    # Save reports
    with open(md_path, "w", encoding="utf-8") as f:
        f.write(analysis_text)
    print(f"Markdown report saved to {md_path}")
    
    generate_html_report(analysis_text, html_path)
    generate_pdf_report(analysis_text, pdf_path)
    
    print("\nAll reports generated successfully!")
    
    # Print console summary
    print_console_summary(analysis_text)

if __name__ == "__main__":
    main()
