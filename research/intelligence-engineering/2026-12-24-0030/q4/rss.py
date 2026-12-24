import sys,gc,pathlib,psutil
sys.path.insert(0,'services/document-worker/src')
from docket.infra.parsing.docling_wrapper import DoclingParser
p=DoclingParser(generate_page_images=False,capture_structure=True)
f=pathlib.Path('services/document-worker/tests/fixtures/pdf_totals/grouped_continued.pdf')
me=psutil.Process()
for i in range(10):
    p.parse("x",f); gc.collect(); print(i,me.memory_info().rss//2**20,"MB",flush=True)
