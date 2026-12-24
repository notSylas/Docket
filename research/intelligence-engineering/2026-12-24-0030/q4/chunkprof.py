import sys,time,cProfile,pstats
sys.path.insert(0,'src')
from docket.infra.parsing.docling_wrapper import DoclingParser
from docket.infra.parsing.chunker import chunk_document
from docket.infra.parsing.recipes import ChunkRecipe, DEFAULT_SPLITTER
p=DoclingParser(generate_page_images=False)
d=p.parse("x","/home/pc/Desktop/Rajdeep_Dev/Docket-product/evals/suites/corpus-design-docs/06_Work_Intelligence_Database_Design_Document_v1.0.docx")
r=ChunkRecipe(300,40,DEFAULT_SPLITTER,"docling","1")
t=d.text_with_page_markers or d.text
print(len(t))
for _ in range(2):
    s=time.perf_counter(); chunk_document(t,r); print("chunk",round(time.perf_counter()-s,3))
pr=cProfile.Profile(); pr.enable(); chunk_document(t,r); pr.disable()
pstats.Stats(pr).sort_stats("cumulative").print_stats(14)
big=(t+"\n")*20
s=time.perf_counter(); chunk_document(big,r); print("20x",len(big),round(time.perf_counter()-s,3))
