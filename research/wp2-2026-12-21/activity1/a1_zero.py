from api import *
import shutil, time
def show(label,r): print(f"{label:46s} -> {r[0]} {json.dumps(r[1])[:230]}")
show('turn: empty utterance',call('POST','/v1/kernel/turns',{'utterance':'','conversation_id':'x','request_id':'r1'}))
show('turn: malformed JSON',call('POST','/v1/kernel/turns',raw='{not json'))
show('turn: missing fields',call('POST','/v1/kernel/turns',{}))
show('evidence/get: unknown chunk',call('POST','/v1/evidence/get',{'chunk_id':'chk_nope'}))
show('tasks cancel: unknown id',call('POST','/v1/tasks/t-nope/cancel',{}))
show('kernel cancel: unknown request',call('POST','/v1/kernel/cancel',{'scope':'task','request_id':'nope'}))
show('imports get: unknown id',call('GET','/v1/imports/nope'))
show('unknown route',call('GET','/v1/nothing'))
print('generations so far:',gens())
