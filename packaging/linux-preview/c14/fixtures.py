"""Original synthetic fixtures; no external document or asset downloads."""
from pathlib import Path
import hashlib,json
from PIL import Image,ImageDraw,ImageFont
from docx import Document
from openpyxl import Workbook
from pptx import Presentation
root=Path('/acceptance/fixtures');root.mkdir(exist_ok=True)
(root/'notes.txt').write_text('Project Falcon has a Q3 delivery deadline. The lighthouse project code is AMBER-42.\n')
(root/'budget.csv').write_text('Project,Amount,Currency\nFalcon,1200,USD\nOrion,3400,USD\n')
(root/'message.eml').write_text('From: synthetic@example.test\nTo: acceptance@example.test\nSubject: Delivery\nContent-Type: text/plain; charset=utf-8\n\nThe synthetic delivery approval code is BLUE-17.\n')
doc=Document();doc.add_heading('Acme contract',0);doc.add_paragraph('Acme Corp contract duration is 48 months. The late delivery penalty is 2.5 percent per week.');doc.save(root/'contract.docx')
w=Workbook();s=w.active;s.append(['Month','Revenue']);s.append(['January',120]);s.append(['February',340]);w.save(root/'revenue.xlsx')
p=Presentation();slide=p.slides.add_slide(p.slide_layouts[1]);slide.shapes.title.text='Roadmap';slide.placeholders[1].text='The Falcon launch milestone is Q3.';p.save(root/'roadmap.pptx')
lines=['Acme Corp contract summary','Contract duration is 48 months.','Late delivery penalty is 2.5 percent per week.']
stream=('BT /F1 18 Tf 40 740 Td '+ ' 0 -30 Td '.join('('+x+') Tj' for x in lines)+' ET').encode()
objs=[b'<< /Type /Catalog /Pages 2 0 R >>',b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>',b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',b'<< /Length '+str(len(stream)).encode()+b' >>\nstream\n'+stream+b'\nendstream']
pdf=bytearray(b'%PDF-1.4\n');off=[0]
for i,o in enumerate(objs,1):off.append(len(pdf));pdf.extend(f'{i} 0 obj\n'.encode()+o+b'\nendobj\n')
x=len(pdf);pdf.extend(b'xref\n0 6\n0000000000 65535 f \n')
for o in off[1:]:pdf.extend(f'{o:010d} 00000 n \n'.encode())
pdf.extend(f'trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n{x}\n%%EOF\n'.encode());(root/'textlayer.pdf').write_bytes(pdf)
im=Image.new('RGB',(1240,1754),'white');d=ImageDraw.Draw(im);font=ImageFont.truetype('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf',44)
for y,line in [(140,'Scanned Invoice 4471'),(240,'Total due 9,250 USD by 30 June')]:d.text((70,y),line,font=font,fill='black')
im.save(root/'scanned.pdf','PDF',resolution=150)
(Path('/acceptance')/'fixture-hashes.json').write_text(json.dumps({p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(root.iterdir())},indent=2)+'\n')
