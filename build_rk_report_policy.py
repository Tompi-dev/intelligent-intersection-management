"""Rebuild the checked RK inspection-policy guide without changing source facts."""
import json
from src.vision import ROOT
from src.vehicle_report_documents import write_word,write_pdf

if __name__=='__main__':
    spec=json.loads((ROOT/'config/rk_report_policy.json').read_text())
    word=ROOT/'output/documents';pdf=ROOT/'output/pdf'
    word.mkdir(parents=True,exist_ok=True);pdf.mkdir(parents=True,exist_ok=True)
    write_word(spec,word/'RK_Vehicle_Inspection_Policy.docx')
    write_pdf(spec,pdf/'RK_Vehicle_Inspection_Policy.pdf')
