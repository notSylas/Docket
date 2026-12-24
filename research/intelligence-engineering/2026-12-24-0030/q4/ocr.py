import sys,time,glob,resource
sys.path.insert(0,'services/document-worker/src')
from docket.infra.parsing.docling_wrapper import DoclingParser
files=sorted(glob.glob('services/document-worker/tests/fixtures/pdf_totals/*.pdf'))+['evals/suites/corpus-synthetic-g6/contract.pdf','tooling/alpha/sample-docs/Staff-Handbook.pdf']
a=DoclingParser(generate_page_images=False,capture_structure=True,native_structure=True,skip_ocr_with_text_layer=False)
b=DoclingParser(generate_page_images=False,capture_structure=True,native_structure=True,skip_ocr_with_text_layer=True)
a.parse("w",files[0]); b.parse("w",files[0])  # warm both
ta=tb=0;same=0
for f in files:
    s=time.perf_counter(); x=a.parse("a",__import__('pathlib').Path(f)); da=time.perf_counter()-s
    s=time.perf_counter(); y=b.parse("b",f); db=time.perf_counter()-s
    ta+=da;tb+=db; eq=(x.text==y.text and x.text_with_page_markers==y.text_with_page_markers and x.structure==y.structure); same+=eq
    print(f.split('/')[-1],round(da,2),round(db,2),"text_equal",eq,len(x.text),len(y.text),flush=True)
print("total",round(ta,1),round(tb,1),"equal",same,"/",len(files),"rssMB",resource.getrusage(resource.RUSAGE_SELF).ru_maxrss//1024)
