"""Use the installed backend and real CPU operators; run in an offline namespace."""
import hashlib
import importlib.metadata as md
import json
from pathlib import Path
import socket
import sys
import traceback

attempts=[]
def audit(event,args):
    if event=='socket.getaddrinfo' or (event=='socket.connect' and args[0].family in (socket.AF_INET,socket.AF_INET6)):
        attempts.append(repr(args));raise PermissionError('Offline CPU parser acceptance refuses network')
sys.addaudithook(audit)
result={'versions':{n:md.version(n) for n in ['torch','torchvision','docling','rapidocr','transformers','setuptools']},'network_attempts':attempts,'checks':{}}
try:
    import torch,torchvision
    assert torch.version.cuda is None and torch.version.hip is None
    assert '+cpu' in torch.__version__ and '+cpu' in torchvision.__version__
    keep=torchvision.ops.nms(torch.tensor([[0.,0.,10.,10.],[0.,0.,10.,10.]]),torch.tensor([.9,.8]),.5)
    assert keep.tolist()==[0]
    result['checks']['native_cpu_nms']='passed'
    from transformers import AutoImageProcessor
    result['checks']['image_processor_import']='passed'
    from docket.infra.parsing.tokens import load_token_counter
    counter=load_token_counter('Qwen/Qwen3-Embedding-0.6B')
    result['checks']['tokenizer']={'name':counter.name}
    from docket.infra.parsing.docling_wrapper import DoclingParser
    parser=DoclingParser(generate_page_images=False)
    for filename,expected in [('textlayer.pdf','Acme'),('scanned.pdf','4471')]:
        path=Path(sys.argv[1])/filename
        parsed=parser.parse('c9-synthetic',path)
        assert expected in parsed.text,(filename,parsed.text)
        result['checks'][filename]={'status':'passed','text':parsed.text,'sha256':hashlib.sha256(path.read_bytes()).hexdigest()}
    result['status']='passed'
except Exception as e:
    result.update(status='failed',error=str(e),traceback=traceback.format_exc())
Path(sys.argv[2]).write_text(json.dumps(result,indent=2)+'\n')
print(json.dumps(result,indent=2))
raise SystemExit(0 if result['status']=='passed' and not attempts else 1)
