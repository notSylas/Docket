import sys,time,json,pathlib
sys.path.insert(0,'services/document-worker/src')
from docling.datamodel.accelerator_options import AcceleratorOptions
from docling.datamodel.pipeline_options import PdfPipelineOptions
from docling.document_converter import DocumentConverter, PdfFormatOption
from docling.datamodel.base_models import InputFormat
import docket.infra.parsing.docling_wrapper as w
from docling.datamodel.accelerator_options import AcceleratorOptions as A
print("default",A().num_threads)
f=pathlib.Path('services/document-worker/tests/fixtures/pdf_totals/grouped_continued.pdf')
outs={}
for n in (4,8,16):
    o=PdfPipelineOptions(do_formula_enrichment=False,generate_page_images=False,images_scale=2.0,queue_max_size=12,accelerator_options=AcceleratorOptions(num_threads=n))
    c=DocumentConverter(format_options={InputFormat.PDF:PdfFormatOption(pipeline_options=o)})
    c.convert(str(f))
    ts=[]
    for _ in range(2):
        s=time.perf_counter(); r=c.convert(str(f)); ts.append(round(time.perf_counter()-s,2))
    outs[n]=r.document.export_to_markdown(); print(n,ts,flush=True)
print("equal 4v8",outs[4]==outs[8],"4v16",outs[4]==outs[16])
