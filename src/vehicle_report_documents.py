"""Native Word and Unicode PDF exports from the same evidence specification."""
import csv
from pathlib import Path
from xml.sax.saxutils import escape


def vehicle_spec(record,image):
    r=record;review=r['review'];d=r['decision']
    photo=r.get('media_kind')=='photo'
    plate=review['plate'] or 'Не распознан / не указан'
    statuses={'not_read':'Не распознан','operator_confirmed':'Подтверждено оператором',
              'operator_entered_unverified':'Ручной ввод, не подтверждён','automatic_unverified':'Автоматическое OCR, не подтверждено человеком'}
    blocks=[('title','Предварительная проверка автомобиля'),
        ('p',r['scope']),
        ('table',[['Поле','Данные'],['ID области фото' if photo else 'ID трека' if r.get('track_confirmed',True) else 'ID неподтверждённого наблюдения',str(r['track_id'])],['Госномер',plate],
            ['Статус номера',statuses.get(review['plate_status'],review['plate_status'])],
            ['Класс модели',r['severity'].upper()],['Источник','Одно фото; без временного подтверждения' if photo else f"Видео, {r['observed_from_s']:.1f}–{r['observed_to_s']:.1f} с"],
            ['Время отчёта',r['generated_at']],['Нормы проверены',r['law_reviewed_at']]]),
        ('heading','Вывод и рекомендуемое действие'),('p',d['title']),('p',d['action']),
        ('heading','Кадр и наблюдения модели'),
        ('p',('Исходная фотография; одна модельная оценка, без повторного подтверждения. ' if photo else f"Кадр {r['representative_time_s']:.1f} с, ближайший к середине наблюдений этого трека. ")+'Рамки являются предложениями модели. Это не подтверждённая техническая диагностика.'),
        ('image',str(image)),
        ('p',f"Наблюдений: {r['observations']}; кадров с предложениями о повреждении: {r['proposal_frames']}. "
             + 'Принятые оценки тяжести по кадрам: '+(', '.join(f'{k} — {v}' for k,v in r['severity_votes'].items()) or 'нет')+'.'),
        ('p','Итоговый класс требует не менее двух принятых оценок и 60% согласия. Неустойчивый результат остаётся Unknown. Число рамок и кадров не равно числу физических дефектов.')]
    if r['types']:
        blocks.append(('table',[['Тип предложения','Макс. score','Кадров']]+[[t['label'],f"{t['max_score']:.3f}",str(t['frames'])] for t in r['types']]))
    blocks += [('heading','Данные очной проверки'),
        ('p','Условия, введённые оператором: '+('; '.join(m['title'] for m in d['legal_matches']) or 'не заявлены')+'.'),
        ('p','Основание проверки: '+(review['inspection_basis'] or 'не представлено')+'. Система независимо не проверяла эти сведения.'),
        ('heading','Правовая справка РК'),('p',d['legal_note'])]
    blocks += [('p','Класс Light, Medium или Severe не является составом правонарушения. Штраф и обязательная замена детали по нему не назначаются.'),
        ('link','При установлении предусмотренных условий: статья 590, часть 5 КоАП РК — 5 МРП. Исключения, отнесённые к части 6, рассматриваются отдельно.',r['law_sources']['koap_590_5']['url']),
        ('link','Статья 590, часть 6 КоАП РК — 15 МРП при управлении с неисправностями тормозной системы, рулевого управления или тягово-сцепного устройства.',r['law_sources']['koap_590_6']['url'])]
    for source in d['sources']:
        if source['id'] not in {'koap_590_5','koap_590_6'}:blocks.append(('link',source['title'],source['url']))
    blocks += [('link','ПДД, п. 12(9): при указанных там критических неисправностях и условиях управление запрещено. По видео тормозная и рулевая системы не диагностируются.',r['law_sources']['pdd_stop']['url']),
        ('link','При фактическом ДТП или вынужденной остановке соблюдайте пп. 44–45 ПДД об аварийной сигнализации и знаке. В предусмотренных случаях знак устанавливается не менее чем за 15 м в населённом пункте и 30 м вне его.',r['law_sources']['pdd_emergency']['url']),
        ('heading','Источник и воспроизводимость'),
        ('p',r['source']['title']+'. '+r['source'].get('scene','')),
        ('link','Источник видео и условия использования',r['source'].get('page','')),
        ('p',f"Идентификатор отчёта: {r['report_id']}. Госномер не устанавливает личность владельца; отчёт не обращается к регистрационным базам."),
        ('p',f"Локализатор: {r['model_manifest'].get('localizer_version','—')}; тяжесть: {r['model_manifest'].get('severity_version','—')}. Точность тяжести на 244 тестовых фотографиях — 66,8%; точность на этом видео не установлена. Локализатор имеет много ошибок и пропусков."),
        ('small','SHA-256 кадра: '+r['evidence_sha256']),
        ('small','SHA-256 правил: '+r['law_rules_sha256']),
        ('p','Штраф не назначен. Юридическое нарушение не установлено. Решение о замене не вынесено. Светофоры этим отчётом не управляются.')]
    if r.get('plate_crop_file'):
        blocks[3:3]=[('p',f"Автоматическое чтение номера, кадр {r['plate_ocr']['time_s']:.1f} с. Изображение для проверки оператором:"),
                     ('image',str(Path(image).parent/r['plate_crop_file']),2.4)]
    return blocks


def _word_hyperlink(p,text,url):
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.opc.constants import RELATIONSHIP_TYPE as RT
    if not url.startswith(('https://','http://')):p.add_run(text);return
    link=OxmlElement('w:hyperlink');link.set(qn('r:id'),p.part.relate_to(url,RT.HYPERLINK,is_external=True))
    run=OxmlElement('w:r');props=OxmlElement('w:rPr')
    color=OxmlElement('w:color');color.set(qn('w:val'),'265D8D');props.append(color)
    run.append(props);content=OxmlElement('w:t');content.text=text;run.append(content);link.append(run);p._p.append(link)


def write_word(blocks,path):
    from docx import Document
    from docx.shared import Inches,Pt,RGBColor
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    doc=Document();sec=doc.sections[0]
    sec.page_width=Inches(8.5);sec.page_height=Inches(11)
    sec.top_margin=sec.bottom_margin=sec.left_margin=sec.right_margin=Inches(1)
    for name in ('Normal','Title','Heading 1','Heading 2','Caption','Header','Footer'):
        style=doc.styles[name];style.font.name='Times New Roman';style.font.size=Pt(12);style.font.color.rgb=RGBColor(0,0,0)
        style.paragraph_format.line_spacing=1.1;style.paragraph_format.space_after=Pt(6)
        for font in style.element.xpath('.//w:rFonts'):
            for attr in ('asciiTheme','hAnsiTheme','eastAsiaTheme','cstheme'):font.attrib.pop(qn('w:'+attr),None)
    doc.styles['Title'].font.size=Pt(18);doc.styles['Title'].font.bold=True
    doc.styles['Heading 1'].font.size=Pt(14);doc.styles['Heading 1'].font.bold=True
    doc.styles['Heading 1'].paragraph_format.space_before=Pt(12)
    for border in doc.styles['Title'].element.xpath('./w:pPr/w:pBdr/w:bottom'):border.set(qn('w:val'),'nil')
    for index,block in enumerate(blocks):
        kind=block[0]
        if kind=='title':doc.add_paragraph(block[1],'Title')
        elif kind=='heading':doc.add_paragraph(block[1],'Heading 1')
        elif kind in {'p','small'}:
            p=doc.add_paragraph(block[1])
            if index+1<len(blocks) and blocks[index+1][0]=='image':p.paragraph_format.keep_with_next=True
            if kind=='small':
                for run in p.runs:run.font.size=Pt(9)
        elif kind=='link':_word_hyperlink(doc.add_paragraph(),block[1],block[2])
        elif kind=='image':doc.add_picture(block[1],width=Inches(block[2] if len(block)>2 else 5.7))
        elif kind=='table':
            rows=block[1];table=doc.add_table(rows=1,cols=len(rows[0]));table.autofit=False
            widths=([1.7,4.8] if len(rows[0])==2 else [3.9,1.3,1.3] if len(rows[0])==3 else [.55,.9,1.25,3.8])
            for col,width in zip(table.columns,widths):col.width=Inches(width)
            for i,row in enumerate(rows):
                cells=table.rows[0].cells if i==0 else table.add_row().cells
                for cell,text,width in zip(cells,row,widths):
                    cell.width=Inches(width);cell.text=str(text)
                    for p in cell.paragraphs:
                        p.paragraph_format.keep_with_next=False
                        p.paragraph_format.space_after=Pt(4)
                        for run in p.runs:run.font.name='Times New Roman';run.font.size=Pt(11);run.bold=i==0
                    tcpr=cell._tc.get_or_add_tcPr();border=OxmlElement('w:tcBorders')
                    for side in ('top','bottom','left','right'):
                        edge=OxmlElement('w:'+side);edge.set(qn('w:val'),'single');edge.set(qn('w:sz'),'4');edge.set(qn('w:color'),'D9D9D9');border.append(edge)
                    tcpr.append(border)
                    if i==0:
                        shade=OxmlElement('w:shd');shade.set(qn('w:fill'),'E7E7E7');tcpr.append(shade)
                if i==0:
                    repeat=OxmlElement('w:tblHeader');table.rows[0]._tr.get_or_add_trPr().append(repeat)
            doc.add_paragraph().paragraph_format.space_after=Pt(0)
    footer=sec.footer.paragraphs[0];footer.add_run('Intersection Lab, предварительная проверка   ')
    field=OxmlElement('w:fldSimple');field.set(qn('w:instr'),'PAGE');footer._p.append(field)
    doc.core_properties.author='Intersection Lab';doc.core_properties.title=blocks[0][1]
    doc.save(path)


def _pdf_fonts():
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    if 'IIMTimes' in pdfmetrics.getRegisteredFontNames():return
    folder=Path('/System/Library/Fonts/Supplemental')
    normal,bold=folder/'Times New Roman.ttf',folder/'Times New Roman Bold.ttf'
    if not normal.is_file():
        for folder in (Path('/usr/share/fonts/truetype/liberation2'),Path('/usr/share/fonts/truetype/liberation')):
            if (folder/'LiberationSerif-Regular.ttf').is_file():
                normal,bold=folder/'LiberationSerif-Regular.ttf',folder/'LiberationSerif-Bold.ttf';break
    if not normal.is_file():
        import matplotlib
        folder=Path(matplotlib.get_data_path())/'fonts/ttf'
        normal,bold=folder/'DejaVuSerif.ttf',folder/'DejaVuSerif-Bold.ttf'
    pdfmetrics.registerFont(TTFont('IIMTimes',str(normal)))
    pdfmetrics.registerFont(TTFont('IIMTimesBold',str(bold)))
    pdfmetrics.registerFontFamily('IIMTimes',normal='IIMTimes',bold='IIMTimesBold',italic='IIMTimes',boldItalic='IIMTimesBold')


def write_pdf(blocks,path):
    from reportlab.platypus import SimpleDocTemplate,Paragraph,Spacer,Table,TableStyle,Image,KeepTogether
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.enums import TA_LEFT
    from reportlab.lib import colors
    from reportlab.lib.utils import ImageReader
    def plain(value):
        if isinstance(value,str):
            for char in ('\u2010','\u2011','\u2012','\u2013','\u2014','\u2212'):value=value.replace(char,'-')
            return value
        if isinstance(value,(list,tuple)):return [plain(v) for v in value]
        return value
    blocks=plain(blocks)
    _pdf_fonts();w=468
    normal=ParagraphStyle('body',fontName='IIMTimes',fontSize=12,leading=13.2,spaceAfter=6)
    title=ParagraphStyle('title',parent=normal,fontName='IIMTimesBold',fontSize=18,leading=20,spaceAfter=12)
    heading=ParagraphStyle('heading',parent=normal,fontName='IIMTimesBold',fontSize=14,leading=16,spaceBefore=12,spaceAfter=6,keepWithNext=True)
    small=ParagraphStyle('small',parent=normal,fontSize=9,leading=11)
    cell=ParagraphStyle('cell',parent=normal,fontSize=11,leading=12.3,spaceAfter=0)
    story=[]
    caption=ParagraphStyle('caption',parent=normal,keepWithNext=True)
    for index,block in enumerate(blocks):
        kind=block[0]
        if kind in {'title','heading','p','small'}:
            style=caption if kind=='p' and index+1<len(blocks) and blocks[index+1][0]=='image' else {'title':title,'heading':heading,'p':normal,'small':small}[kind]
            story.append(Paragraph(escape(block[1]),style))
        elif kind=='link':
            text=escape(block[1]);url=block[2]
            if url.startswith(('https://','http://')):text=f'<link href="{escape(url, {chr(34): "&quot;"})}" color="#265D8D">{text}</link>'
            story.append(Paragraph(text,normal))
        elif kind=='image':
            iw,ih=ImageReader(block[1]).getSize();width=block[2]*72 if len(block)>2 else 410
            story.append(Image(block[1],width=width,height=width*ih/iw));story.append(Spacer(1,8))
        elif kind=='table':
            rows=block[1];n=len(rows[0]);widths=[122,346] if n==2 else [280,94,94] if n==3 else [40,65,90,273]
            content=[[Paragraph(('<b>'+escape(str(v))+'</b>') if i==0 else escape(str(v)),cell) for v in row] for i,row in enumerate(rows)]
            table=Table(content,colWidths=widths,repeatRows=1,hAlign='LEFT')
            table.setStyle(TableStyle([('GRID',(0,0),(-1,-1),.5,colors.HexColor('#D9D9D9')),('BACKGROUND',(0,0),(-1,0),colors.HexColor('#E7E7E7')),('VALIGN',(0,0),(-1,-1),'TOP'),('LEFTPADDING',(0,0),(-1,-1),7),('RIGHTPADDING',(0,0),(-1,-1),7),('TOPPADDING',(0,0),(-1,-1),5),('BOTTOMPADDING',(0,0),(-1,-1),5)]))
            story += [table,Spacer(1,8)]
    def footer(canvas,doc):
        canvas.setFont('IIMTimes',9);canvas.drawString(72,44,'Intersection Lab, предварительная проверка');canvas.drawRightString(540,44,str(doc.page))
    doc=SimpleDocTemplate(str(path),pagesize=(612,792),rightMargin=72,leftMargin=72,topMargin=72,bottomMargin=64,
        title=blocks[0][1],author='Intersection Lab')
    doc.build(story,onFirstPage=footer,onLaterPages=footer)


def write_vehicle_documents(record,image,out):
    out=Path(out);spec=vehicle_spec(record,image)
    write_word(spec,out/'report.docx');write_pdf(spec,out/'report.pdf')


def write_summary_documents(records,out):
    out=Path(out)
    table=[['ID','Класс','Госномер','Результат']]
    for r in records:table.append([str(r['track_id']),r['severity'].upper(),r['review']['plate'] or 'Не распознан',r['decision']['title']])
    blocks=[('title','Сводка предварительной проверки'),
        ('p',f"Отдельных отчётов: {len(records)}. Дата: {records[0]['generated_at']}. Нормы РК проверены: {records[0]['law_reviewed_at']}."),
        ('p','Строка относится к ID трека, а не к установленной личности или зарегистрированному владельцу. Госномер OCR требует проверки; отсутствие номера в видео не доказывает нарушение.'),
        ('table',table),
        ('p','Все документы носят предварительный характер. Автоматические штрафы не назначаются. Классы тяжести модели не являются юридической квалификацией.'),
        ('p',records[0]['decision']['legal_note'])]
    write_word(blocks,out/'summary.docx');write_pdf(blocks,out/'summary.pdf')
    with (out/'summary.csv').open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.writer(f);writer.writerow(['track_id','severity','plate','plate_status','action','fine_issued'])
        for r in records:
            values=[r['track_id'],r['severity'],r['review']['plate'] or '',r['review']['plate_status'],r['decision']['title'],False]
            writer.writerow(["'"+v if isinstance(v,str) and v.startswith(('=','+','-','@','\t','\r')) else v for v in values])
