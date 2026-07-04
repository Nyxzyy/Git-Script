#!/usr/bin/env python3
import os
import re
import sys
import argparse
import subprocess
from datetime import datetime, timedelta
import concurrent.futures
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
        '\u2011': '-',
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
    """Generate a clean PDF report from markdown content using FPDF2 and native tables."""
    print("Generating PDF report...")
    
    # We want to separate markdown text into normal blocks and table blocks
    lines = markdown_content.split("\n")
    blocks = []
    current_block = []
    in_table = False
    
    for line in lines:
        is_table_line = line.strip().startswith("|") and line.strip().endswith("|")
        if is_table_line:
            if not in_table:
                # Save the previous text block
                if current_block:
                    blocks.append(("text", "\n".join(current_block)))
                    current_block = []
                in_table = True
            current_block.append(line)
        else:
            if in_table:
                # Save the table block
                if current_block:
                    blocks.append(("table", current_block))
                    current_block = []
                in_table = False
            current_block.append(line)
            
    if current_block:
        if in_table:
            blocks.append(("table", current_block))
        else:
            blocks.append(("text", "\n".join(current_block)))

    def parse_markdown_table(table_lines):
        rows = []
        for l in table_lines:
            # Strip outer pipes and split by pipe
            parts = [p.strip() for p in l.strip().strip("|").split("|")]
            # Skip the separator line like |---|---|
            if all(re.match(r'^:?-+:?$', p) for p in parts if p):
                continue
            # Clean formatting symbols
            clean_parts = []
            for p in parts:
                p = re.sub(r'\*\*|__', '', p)
                p = re.sub(r'\*|_', '', p)
                clean_parts.append(p)
            rows.append(clean_parts)
        return rows

    class PDF(FPDF):
        def header(self):
            self.set_font('helvetica', 'B', 14)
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
    pdf.set_font("helvetica", size=10)
    pdf.set_text_color(30, 41, 59) # dark slate text
    
    for block_type, content in blocks:
        if block_type == "text":
            if not content.strip():
                continue
            # Convert markdown block to basic HTML
            html_content = markdown.markdown(content)
            # Remove any stray table HTML that might have been processed
            html_content = re.sub(r'<table>.*?</table>', '', html_content, flags=re.DOTALL)
            html_content = re.sub(r'<blockquote>(.*?)</blockquote>', r'<p><i>\1</i></p>', html_content, flags=re.DOTALL)
            html_content = re.sub(r'<pre><code[^>]*>(.*?)</code></pre>', r'<pre>\1</pre>', html_content, flags=re.DOTALL)
            
            pdf_html = sanitize_for_pdf(html_content)
            try:
                pdf.write_html(pdf_html)
            except Exception as e:
                # Fallback to plain text write
                pdf.write(5, sanitize_for_pdf(content))
        
        elif block_type == "table":
            rows = parse_markdown_table(content)
            if not rows:
                continue
            
            pdf.ln(3)
            # Let's count columns and assign proportional widths
            num_cols = len(rows[0])
            col_widths = None
            if num_cols == 3:
                # Commit | Date / Time | Subject
                col_widths = (25, 35, 130)
            elif num_cols == 4:
                # Commit | AI-Assisted | Traditional | Rationale
                col_widths = (30, 25, 25, 110)
            elif num_cols == 5:
                col_widths = (25, 30, 30, 30, 75)
            elif num_cols == 6:
                col_widths = (20, 25, 25, 25, 25, 70)
                
            try:
                pdf.set_draw_color(220, 225, 230)
                with pdf.table(col_widths=col_widths, text_align="LEFT", line_height=5.5) as t:
                    # Header row
                    hdr_row = t.row()
                    pdf.set_font("helvetica", "B", 9)
                    for cell_text in rows[0]:
                        hdr_row.cell(sanitize_for_pdf(cell_text))
                        
                    # Data rows
                    pdf.set_font("helvetica", "", 8.5)
                    for row in rows[1:]:
                        data_row = t.row()
                        for cell_text in row:
                            data_row.cell(sanitize_for_pdf(cell_text))
                pdf.ln(3)
            except Exception as e:
                print(f"Error rendering table in PDF: {e}. Falling back to text list.", file=sys.stderr)
                pdf.set_font("helvetica", "", 8.5)
                for row in rows:
                    pdf.write(5, " | ".join(sanitize_for_pdf(c) for c in row) + "\n")
                pdf.ln(3)
                
    try:
        pdf.output(output_path)
        print(f"PDF report successfully saved to {output_path}")
    except PermissionError:
        print(f"\n[Warning] Permission denied when writing to {output_path}.", file=sys.stderr)
        print("Please make sure the PDF file is not open in another application (like a PDF reader or browser) and try again.", file=sys.stderr)


def generate_html_report(markdown_content, avg_metrics, output_path):
    """Generate a premium-designed responsive HTML report from markdown content."""
    print("Generating HTML report...")
    
    quality_score = f"{avg_metrics['quality_score']:.1f}/10" if avg_metrics['quality_score'] is not None else "N/A"
    ai_opt = f"{avg_metrics['ai_optimistic']:.1f} Hours" if avg_metrics['ai_optimistic'] is not None else "N/A"
    ai_real = f"{avg_metrics['ai_realistic']:.1f} Hours" if avg_metrics['ai_realistic'] is not None else "N/A"
    ai_pess = f"{avg_metrics['ai_pessimistic']:.1f} Hours" if avg_metrics['ai_pessimistic'] is not None else "N/A"
    trad = f"{avg_metrics['trad_hours']:.1f} Hours" if avg_metrics['trad_hours'] is not None else "N/A"
    
    # Calculate efficiency multiplier dynamically
    multiplier_str = "N/A"
    if avg_metrics['trad_hours'] is not None and avg_metrics['ai_realistic'] is not None:
        if avg_metrics['ai_realistic'] > 0:
            mult = avg_metrics['trad_hours'] / avg_metrics['ai_realistic']
            multiplier_str = f"{mult:.1f}x Speedup"
        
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
    <link href="https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:wght@300;400;500;600;700;800&family=Outfit:wght@300;400;500;600;700;800&family=Fira+Code:wght@400;500&display=swap" rel="stylesheet">
    <style>
        :root {{
            --bg-color: #070913;
            --card-bg: rgba(17, 24, 39, 0.45);
            --border-color: rgba(255, 255, 255, 0.06);
            --text-main: #f3f4f6;
            --text-muted: #9ca3af;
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
            font-family: 'Plus Jakarta Sans', sans-serif;
            background-color: var(--bg-color);
            color: var(--text-main);
            line-height: 1.625;
            padding: 3rem 1.5rem;
            background-image: 
                radial-gradient(circle at 10% 20%, rgba(6, 182, 212, 0.12) 0%, transparent 40%),
                radial-gradient(circle at 90% 80%, rgba(139, 92, 246, 0.1) 0%, transparent 40%);
            background-attachment: fixed;
        }}
        
        /* Load Animation */
        @keyframes fadeIn {{
            from {{ opacity: 0; transform: translateY(12px); }}
            to {{ opacity: 1; transform: translateY(0); }}
        }}
        
        .container {{
            max-width: 1050px;
            margin: 0 auto;
            animation: fadeIn 0.7s cubic-bezier(0.16, 1, 0.3, 1) forwards;
        }}
        
        /* App Header Branding */
        .app-header {{
            display: flex;
            justify-content: space-between;
            align-items: center;
            margin-bottom: 2.5rem;
            border-bottom: 1px solid var(--border-color);
            padding-bottom: 1.75rem;
        }}
        
        .brand {{
            display: flex;
            align-items: center;
            gap: 1rem;
        }}
        
        .brand-icon {{
            width: 44px;
            height: 44px;
            color: var(--accent-primary);
            filter: drop-shadow(0 0 10px rgba(6, 182, 212, 0.35));
        }}
        
        .brand-text h1 {{
            font-family: 'Outfit', sans-serif;
            font-size: 1.9rem;
            font-weight: 800;
            background: linear-gradient(135deg, #06b6d4 0%, #10b981 100%);
            -webkit-background-clip: text;
            -webkit-text-fill-color: transparent;
            line-height: 1.15;
            letter-spacing: -0.02em;
        }}
        
        .brand-text .highlight {{
            font-weight: 300;
            color: var(--text-main);
            background: none;
            -webkit-text-fill-color: initial;
        }}
        
        .brand-sub {{
            font-size: 0.76rem;
            color: var(--text-muted);
            letter-spacing: 0.06em;
            text-transform: uppercase;
            font-weight: 600;
            margin-top: 0.15rem;
        }}
        
        .header-meta {{
            display: flex;
            gap: 0.75rem;
        }}
        
        .meta-pill {{
            display: inline-flex;
            align-items: center;
            gap: 0.4rem;
            padding: 0.4rem 0.85rem;
            border-radius: 9999px;
            font-size: 0.8rem;
            font-weight: 600;
            border: 1px solid var(--border-color);
            background: rgba(30, 41, 59, 0.2);
        }}
        
        .meta-pill.branch {{
            color: var(--accent-secondary);
            border-color: rgba(16, 185, 129, 0.18);
            background: rgba(16, 185, 129, 0.05);
        }}
        
        .meta-pill.date {{
            color: var(--text-muted);
        }}
        
        /* Dashboard Layout */
        .metrics-grid {{
            display: grid;
            grid-template-columns: repeat(3, 1fr);
            gap: 1rem;
            margin-bottom: 2.5rem;
        }}
        
        .metric-card {{
            background: rgba(17, 24, 39, 0.55);
            backdrop-filter: blur(12px);
            -webkit-backdrop-filter: blur(12px);
            border: 1px solid var(--border-color);
            border-radius: 14px;
            padding: 1.25rem 1rem;
            text-align: center;
            position: relative;
            overflow: hidden;
            box-shadow: 0 4px 20px rgba(0, 0, 0, 0.35);
            transition: transform 0.25s cubic-bezier(0.16, 1, 0.3, 1), border-color 0.2s ease, box-shadow 0.2s ease;
        }}
        
        .metric-card:hover {{
            transform: translateY(-3px);
            box-shadow: 0 8px 30px rgba(0, 0, 0, 0.5);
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
            background: linear-gradient(90deg, #06b6d4, #0891b2);
        }}
        .metric-card.quality:hover {{
            border-color: rgba(6, 182, 212, 0.3);
        }}
        
        .metric-card.trad::before {{
            background: linear-gradient(90deg, #6b7280, #374151);
        }}
        .metric-card.trad:hover {{
            border-color: rgba(156, 163, 175, 0.3);
        }}
        
        .metric-card.ai-opt::before {{
            background: linear-gradient(90deg, #10b981, #059669);
        }}
        .metric-card.ai-opt:hover {{
            border-color: rgba(16, 185, 129, 0.3);
        }}
        
        .metric-card.ai-real::before {{
            background: linear-gradient(90deg, #ec4899, #8b5cf6);
        }}
        .metric-card.ai-real:hover {{
            border-color: rgba(236, 72, 153, 0.3);
        }}
        
        .metric-card.ai-pess::before {{
            background: linear-gradient(90deg, #ef4444, #f97316);
        }}
        .metric-card.ai-pess:hover {{
            border-color: rgba(239, 68, 68, 0.3);
        }}
        
        .metric-card.multiplier::before {{
            background: linear-gradient(90deg, #8b5cf6, #3b82f6);
        }}
        .metric-card.multiplier:hover {{
            border-color: rgba(139, 92, 246, 0.3);
        }}
        
        .metric-label {{
            display: block;
            font-size: 0.7rem;
            font-weight: 700;
            text-transform: uppercase;
            letter-spacing: 0.06em;
            color: var(--text-muted);
            margin-bottom: 0.6rem;
        }}
        
        .metric-value {{
            display: block;
            font-size: 1.65rem;
            font-weight: 800;
            line-height: 1.15;
            margin-bottom: 0.45rem;
            font-family: 'Outfit', sans-serif;
            letter-spacing: -0.01em;
        }}
        
        .metric-card.quality .metric-value {{
            background: linear-gradient(135deg, #06b6d4 0%, #10b981 100%);
            -webkit-background-clip: text;
            -webkit-text-fill-color: transparent;
        }}
        
        .metric-card.trad .metric-value {{
            background: linear-gradient(135deg, #9ca3af 0%, #4b5563 100%);
            -webkit-background-clip: text;
            -webkit-text-fill-color: transparent;
        }}
        
        .metric-card.ai-opt .metric-value {{
            background: linear-gradient(135deg, #34d399 0%, #059669 100%);
            -webkit-background-clip: text;
            -webkit-text-fill-color: transparent;
        }}
        
        .metric-card.ai-real .metric-value {{
            background: linear-gradient(135deg, #f472b6 0%, #8b5cf6 100%);
            -webkit-background-clip: text;
            -webkit-text-fill-color: transparent;
        }}
        
        .metric-card.ai-pess .metric-value {{
            background: linear-gradient(135deg, #fb7185 0%, #ea580c 100%);
            -webkit-background-clip: text;
            -webkit-text-fill-color: transparent;
        }}
        
        .metric-card.multiplier .metric-value {{
            background: linear-gradient(135deg, #a78bfa 0%, #3b82f6 100%);
            -webkit-background-clip: text;
            -webkit-text-fill-color: transparent;
        }}
        
        .metric-desc {{
            font-size: 0.68rem;
            color: var(--text-muted);
            line-height: 1.35;
        }}
        
        .report-card {{
            background: var(--card-bg);
            backdrop-filter: blur(20px);
            -webkit-backdrop-filter: blur(20px);
            border: 1px solid var(--border-color);
            border-radius: 18px;
            padding: 3rem;
            box-shadow: 0 15px 45px -10px rgba(0, 0, 0, 0.6), 
                        0 1px 3px rgba(255, 255, 255, 0.04) inset;
        }}
        
        /* Markdown Element Styling */
        h2 {{
            font-family: 'Outfit', sans-serif;
            font-size: 1.6rem;
            font-weight: 700;
            color: var(--text-main);
            margin-top: 2.5rem;
            margin-bottom: 1.25rem;
            border-left: 4px solid var(--accent-primary);
            padding-left: 0.85rem;
            letter-spacing: -0.015em;
            padding-bottom: 0.1rem;
            border-bottom: 1px solid rgba(255, 255, 255, 0.04);
        }}
        
        h3 {{
            font-family: 'Outfit', sans-serif;
            font-size: 1.25rem;
            font-weight: 600;
            color: var(--text-main);
            margin-top: 1.75rem;
            margin-bottom: 0.75rem;
        }}
        
        p {{
            color: var(--text-muted);
            margin-bottom: 1.35rem;
            font-size: 1rem;
            font-weight: 400;
        }}
        
        /* Custom Bullet Styling */
        ul {{
            list-style: none;
            margin-left: 1.5rem;
            margin-bottom: 1.5rem;
            color: var(--text-muted);
        }}
        
        ul li {{
            margin-bottom: 0.6rem;
            font-size: 1rem;
            position: relative;
        }}
        
        ul li::before {{
            content: '';
            position: absolute;
            left: -1.25rem;
            top: 0.6rem;
            width: 5px;
            height: 5px;
            background-color: var(--accent-primary);
            border-radius: 50%;
            box-shadow: 0 0 5px var(--accent-primary);
        }}
        
        ol {{
            margin-left: 1.5rem;
            margin-bottom: 1.5rem;
            color: var(--text-muted);
        }}
        
        ol li {{
            margin-bottom: 0.6rem;
            font-size: 1rem;
        }}
        
        code {{
            font-family: 'Fira Code', monospace;
            background-color: rgba(6, 182, 212, 0.08);
            padding: 0.15rem 0.35rem;
            border-radius: 4px;
            font-size: 0.88em;
            color: var(--accent-primary);
            border: 1px solid rgba(6, 182, 212, 0.15);
        }}
        
        pre {{
            background-color: #04060d;
            border: 1px solid var(--border-color);
            border-radius: 10px;
            padding: 1.25rem;
            overflow-x: auto;
            margin-bottom: 1.75rem;
            box-shadow: 0 8px 24px rgba(0, 0, 0, 0.5);
            position: relative;
        }}
        
        pre::after {{
            content: 'CODE';
            position: absolute;
            top: 8px;
            right: 14px;
            font-size: 0.65rem;
            color: rgba(255, 255, 255, 0.2);
            font-family: 'Outfit', sans-serif;
            font-weight: 700;
            letter-spacing: 0.08em;
        }}
        
        pre code {{
            background-color: transparent;
            padding: 0;
            color: #38bdf8; /* Light blue code */
            font-size: 0.9em;
            border: none;
        }}
        
        blockquote {{
            border-left: 4px solid var(--accent-secondary);
            background: linear-gradient(90deg, rgba(16, 185, 129, 0.04) 0%, transparent 100%);
            padding: 1.25rem 1.75rem;
            margin: 1.75rem 0;
            border-radius: 0 10px 10px 0;
            font-style: italic;
            box-shadow: -4px 0 0 var(--accent-secondary);
        }}
        
        blockquote p {{
            color: var(--text-main);
            margin-bottom: 0;
            font-size: 1.05rem;
        }}
        
        /* Premium Responsive Table */
        table {{
            width: 100%;
            border-collapse: separate;
            border-spacing: 0;
            margin: 1.5rem 0 2.25rem 0;
            font-size: 0.92rem;
            border: 1px solid var(--border-color);
            border-radius: 8px;
            overflow: hidden;
            background: rgba(15, 23, 42, 0.25);
        }}
        
        th, td {{
            padding: 0.9rem 1.2rem;
            text-align: left;
        }}
        
        th {{
            background-color: rgba(30, 41, 59, 0.5);
            color: var(--text-main);
            font-weight: 600;
            border-bottom: 1px solid var(--border-color);
            font-family: 'Outfit', sans-serif;
            font-size: 0.85rem;
            text-transform: uppercase;
            letter-spacing: 0.06em;
        }}
        
        td {{
            color: var(--text-muted);
            border-bottom: 1px solid rgba(255, 255, 255, 0.03);
        }}
        
        tr:last-child td {{
            border-bottom: none;
        }}
        
        tr:hover td {{
            color: var(--text-main);
            background-color: rgba(255, 255, 255, 0.015);
        }}
        
        hr {{
            border: 0;
            height: 1px;
            background: linear-gradient(to right, var(--border-color), transparent);
            margin: 2.5rem 0;
        }}
        
        .highlight {{
            color: var(--accent-primary);
            font-weight: 600;
        }}
        
        /* Subtle interactive transitions */
        .report-card:hover {{
            border-color: rgba(6, 182, 212, 0.12);
            transition: all 0.3s ease;
        }}
        
        @media (max-width: 768px) {{
            .metrics-grid {{
                grid-template-columns: repeat(2, 1fr) !important;
            }}
        }}
        @media (max-width: 480px) {{
            .metrics-grid {{
                grid-template-columns: 1fr !important;
            }}
        }}
        
        footer.report-footer {{
            text-align: center;
            margin-top: 3.5rem;
            color: var(--text-muted);
            font-size: 0.82rem;
            border-top: 1px solid var(--border-color);
            padding-top: 1.5rem;
        }}
    </style>
</head>
<body>
    <div class="container">
        <header class="app-header">
            <div class="brand">
                <svg class="brand-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">
                    <circle cx="18" cy="18" r="3"></circle>
                    <circle cx="6" cy="6" r="3"></circle>
                    <circle cx="6" cy="18" r="3"></circle>
                    <path d="M18 15V9a4 4 0 0 0-4-4H9"></path>
                    <line x1="6" y1="9" x2="6" y2="15"></line>
                </svg>
                <div class="brand-text">
                    <h1>GitCommit<span class="highlight">Lens</span></h1>
                    <p class="brand-sub">AI-Powered Developer Analytics</p>
                </div>
            </div>
            <div class="header-meta">
                <span class="meta-pill branch">
                    <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2.2"><path d="M6 3v12M18 9a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM6 21a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM18 21a3 3 0 1 0 0-6 3 3 0 0 0 0 6z"/></svg>
                    main
                </span>
                <span class="meta-pill date">{datetime.now().strftime("%Y-%m-%d %H:%M")}</span>
            </div>
        </header>
        
        <div class="metrics-grid">
            <div class="metric-card quality">
                <span class="metric-label">Code Quality Score</span>
                <span class="metric-value">{quality_score}</span>
                <span class="metric-desc">Overall score out of 10.</span>
            </div>
            <div class="metric-card trad">
                <span class="metric-label">Traditional Hours</span>
                <span class="metric-value">{trad}</span>
                <span class="metric-desc">Manually written estimate.</span>
            </div>
            <div class="metric-card ai-opt">
                <span class="metric-label">AI-Optimistic</span>
                <span class="metric-value">{ai_opt}</span>
                <span class="metric-desc">Best case AI workflow.</span>
            </div>
            <div class="metric-card ai-real">
                <span class="metric-label">AI-Realistic</span>
                <span class="metric-value">{ai_real}</span>
                <span class="metric-desc">Realistic/actual AI workflow.</span>
            </div>
            <div class="metric-card ai-pess">
                <span class="metric-label">AI-Pessimistic</span>
                <span class="metric-value">{ai_pess}</span>
                <span class="metric-desc">Worst case AI workflow.</span>
            </div>
            <div class="metric-card multiplier">
                <span class="metric-label">AI Speedup Leverage</span>
                <span class="metric-value">{multiplier_str}</span>
                <span class="metric-desc">Productivity multiplier.</span>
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
    try:
        with open(output_path, "w", encoding="utf-8") as f:
            f.write(html_template)
        print(f"HTML report successfully saved to {output_path}")
    except PermissionError:
        print(f"\n[Warning] Permission denied when writing to {output_path}.", file=sys.stderr)
        print("Please make sure the HTML file is not open or locked and try again.", file=sys.stderr)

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
        "- **Calibrate for an AI-Assisted workflow**: Assume the developer used state-of-the-art AI coding tools (e.g., Gemini, Copilot) for assistance. Evaluate how this speeded up creation (e.g. boilerplate, configs) but also where it introduced debugging/prompting overhead.\n"
        "- Provide a comparison of estimated **Traditional Hours** (manual writing) vs. **AI-Assisted Hours** (taking into account AI leverage under three scenarios: Optimistic, Realistic, and Pessimistic) for each commit, and explain the productivity multiplier.\n"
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
        "- **Estimated Traditional Hours:** [Hours] Hours (e.g., 10.0 Hours)\n"
        "- **AI-Optimistic Hours:** [Hours] Hours (e.g., 4.0 Hours)\n"
        "- **AI-Realistic Hours:** [Hours] Hours (e.g., 5.5 Hours)\n"
        "- **AI-Pessimistic Hours:** [Hours] Hours (e.g., 8.0 Hours)\n\n"
        "Then proceed with the detailed sections:\n\n"
        "1. **Overview & Summary**: Briefly summarize the scope of changes, the frequency of commits, and the overall trajectory of development.\n\n"
        "2. **Code Quality Analysis**:\n"
        "   - Assess readability, design patterns, modularity, and structure.\n"
        "   - Identify any potential bugs, edge cases, performance concerns, or security risks.\n"
        "   - Rate the overall code quality on a scale of 1-10 with reasoning.\n\n"
        "3. **Development Effort & Hours Estimate (AI vs. Traditional)**:\n"
        "   - Estimate the Traditional Hours vs. AI-Assisted Hours (defining Optimistic, Realistic, and Pessimistic scenarios) spent on each commit individually.\n"
        "   - Explain why, factoring in how AI helped accelerate boilerplate, styling, etc., or introduced debugging/review cycles.\n"
        "   - Estimate the total hours for all scenarios. Explain the overall efficiency multiplier (Traditional Hours / AI-Realistic Hours).\n"
        "   - Break down the AI-assisted estimation (Realistic scenario) into: Logic implementation, Refactoring/Cleanup, Setup/Configuration, and Debugging/Testing.\n\n"
        "4. **Recommendations**: Concrete, actionable suggestions for improving code quality, testing, or architectural design based on the commits.\n"
    )
    
    return system_prompt, user_prompt

def parse_metrics(analysis_text):
    """Parse metrics (Quality, Traditional Hours, AI-Optimistic, AI-Realistic, AI-Pessimistic) from AI output."""
    quality_score = None
    trad_hours = None
    ai_optimistic = None
    ai_realistic = None
    ai_pessimistic = None
    
    # Extract Overall Code Quality Score
    score_match = re.search(r'Overall Code Quality Score:.*?\b([0-9]+(?:\.[0-9]+)?\s*/\s*10)', analysis_text, re.IGNORECASE)
    if not score_match:
        score_match = re.search(r'([0-9]+(?:\.[0-9]+)?\s*/\s*10)', analysis_text)
    if score_match:
        try:
            quality_score = float(re.search(r'([0-9]+(?:\.[0-9]+)?)', score_match.group(1)).group(1))
        except Exception:
            pass
            
    # Extract Traditional Hours (handling smart dashes/non-breaking spaces)
    trad_match = re.search(r'Traditional.*?([0-9]+(?:\.[0-9]+)?)\s*(?:Hours?|h\b)', analysis_text, re.IGNORECASE)
    if trad_match:
        try:
            trad_hours = float(trad_match.group(1))
        except Exception:
            pass
            
    # Extract AI Optimistic (handling smart dashes/non-breaking spaces)
    opt_match = re.search(r'AI.*?Optimistic.*?([0-9]+(?:\.[0-9]+)?)\s*(?:Hours?|h\b)', analysis_text, re.IGNORECASE)
    if opt_match:
        try:
            ai_optimistic = float(opt_match.group(1))
        except Exception:
            pass
            
    # Extract AI Realistic (handling smart dashes/non-breaking spaces)
    real_match = re.search(r'AI.*?Realistic.*?([0-9]+(?:\.[0-9]+)?)\s*(?:Hours?|h\b)', analysis_text, re.IGNORECASE)
    if real_match:
        try:
            ai_realistic = float(real_match.group(1))
        except Exception:
            pass
            
    # Extract AI Pessimistic (handling smart dashes/non-breaking spaces)
    pess_match = re.search(r'AI.*?Pessimistic.*?([0-9]+(?:\.[0-9]+)?)\s*(?:Hours?|h\b)', analysis_text, re.IGNORECASE)
    if pess_match:
        try:
            ai_pessimistic = float(pess_match.group(1))
        except Exception:
            pass
            
    return {
        "quality_score": quality_score,
        "trad_hours": trad_hours,
        "ai_optimistic": ai_optimistic,
        "ai_realistic": ai_realistic,
        "ai_pessimistic": ai_pessimistic
    }

def aggregate_metrics(metrics_list):
    """Aggregate metrics list by averaging non-None values."""
    avg_metrics = {}
    for key in ["quality_score", "trad_hours", "ai_optimistic", "ai_realistic", "ai_pessimistic"]:
        valid_vals = [m[key] for m in metrics_list if m[key] is not None]
        avg_metrics[key] = sum(valid_vals) / len(valid_vals) if valid_vals else None
    return avg_metrics

def print_console_summary(avg_metrics):
    """Helper to display a pretty console summary of the averaged metrics."""
    print("\n" + "=" * 50)
    print("             COMMIT CONVERGENT SUMMARY             ")
    print("=" * 50)
    
    quality_score = f"{avg_metrics['quality_score']:.1f} / 10" if avg_metrics['quality_score'] is not None else "Not found"
    trad = f"{avg_metrics['trad_hours']:.1f} Hours" if avg_metrics['trad_hours'] is not None else "Not found"
    ai_opt = f"{avg_metrics['ai_optimistic']:.1f} Hours" if avg_metrics['ai_optimistic'] is not None else "Not found"
    ai_real = f"{avg_metrics['ai_realistic']:.1f} Hours" if avg_metrics['ai_realistic'] is not None else "Not found"
    ai_pess = f"{avg_metrics['ai_pessimistic']:.1f} Hours" if avg_metrics['ai_pessimistic'] is not None else "Not found"
            
    print(f"Code Quality Score:       {quality_score}")
    print(f"Traditional Man-Hours:    {trad}")
    print(f"AI-Optimistic Effort:     {ai_opt}")
    print(f"AI-Realistic Effort:      {ai_real}")
    print(f"AI-Pessimistic Effort:    {ai_pess}")
    print("=" * 50 + "\n")

def main():
    parser = argparse.ArgumentParser(description="Analyze recent Git commits using OpenRouter API.")
    parser.add_argument("--days", type=int, default=7, help="Number of days back to look for commits.")
    parser.add_argument("--repo", type=str, default=".", help="Path to the local Git repository.")
    parser.add_argument("--out-dir", type=str, default=".", help="Directory where reports should be saved.")
    parser.add_argument("--runs", type=int, default=2, help="Number of AI model queries to aggregate for accuracy.")
    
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
    
    # Make parallel API calls to aggregate time estimates
    print(f"Performing {args.runs} parallel analysis runs to aggregate time and score metrics...")
    
    results = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.runs) as executor:
        futures = [executor.submit(call_openrouter_api, API_KEY, system_prompt, user_prompt) for _ in range(args.runs)]
        for f in concurrent.futures.as_completed(futures):
            try:
                results.append(f.result())
            except Exception as e:
                print(f"Error during one of the analysis runs: {e}", file=sys.stderr)
                
    if not results:
        print("Error: All API calls failed.", file=sys.stderr)
        sys.exit(1)
        
    print(f"Successfully finished {len(results)}/{args.runs} runs.")
    
    # Parse metrics for each run
    metrics_list = []
    for res in results:
        metrics_list.append(parse_metrics(res))
        
    # Aggregate metrics
    avg_metrics = aggregate_metrics(metrics_list)
    
    # Choose the first successful run as the base report markdown body
    base_report = results[0]
    
    # Remove the ratings card from the base report if present
    cleaned_markdown = re.sub(r'## 📌 Summary Ratings.*?(?=\n#|\n##|\n1\.)', '', base_report, flags=re.DOTALL)
    # Strip leading extra headers/whitespace if any
    cleaned_markdown = cleaned_markdown.strip()
    
    # Formulate new aggregated header block
    quality_score = f"{avg_metrics['quality_score']:.1f}/10" if avg_metrics['quality_score'] is not None else "N/A"
    ai_opt = f"{avg_metrics['ai_optimistic']:.1f} Hours" if avg_metrics['ai_optimistic'] is not None else "N/A"
    ai_real = f"{avg_metrics['ai_realistic']:.1f} Hours" if avg_metrics['ai_realistic'] is not None else "N/A"
    ai_pess = f"{avg_metrics['ai_pessimistic']:.1f} Hours" if avg_metrics['ai_pessimistic'] is not None else "N/A"
    trad = f"{avg_metrics['trad_hours']:.1f} Hours" if avg_metrics['trad_hours'] is not None else "N/A"
    
    multiplier_str = "N/A"
    if avg_metrics['trad_hours'] is not None and avg_metrics['ai_realistic'] is not None:
        if avg_metrics['ai_realistic'] > 0:
            mult = avg_metrics['trad_hours'] / avg_metrics['ai_realistic']
            multiplier_str = f"{mult:.1f}x Speedup"
            
    agg_header = f"""## 📌 Summary Ratings (Averaged over {len(results)} runs)
- **Overall Code Quality Score:** **{quality_score}**
- **Estimated Traditional Hours:** **{trad}**
- **AI-Optimistic Hours:** **{ai_opt}**
- **AI-Realistic Hours:** **{ai_real}**
- **AI-Pessimistic Hours:** **{ai_pess}**
- **AI Leverage Gain:** **{multiplier_str}**

---

"""
    final_report_md = agg_header + cleaned_markdown
    
    # Define file paths
    os.makedirs(args.out_dir, exist_ok=True)
    md_path = os.path.join(args.out_dir, "report.md")
    html_path = os.path.join(args.out_dir, "report.html")
    pdf_path = os.path.join(args.out_dir, "report.pdf")
    
    # Save reports
    with open(md_path, "w", encoding="utf-8") as f:
        f.write(final_report_md)
    print(f"Markdown report saved to {md_path}")
    
    generate_html_report(final_report_md, avg_metrics, html_path)
    generate_pdf_report(final_report_md, pdf_path)
    
    print("\nAll reports generated successfully!")
    
    # Print console summary
    print_console_summary(avg_metrics)

if __name__ == "__main__":
    main()
