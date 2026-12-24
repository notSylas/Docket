import sys,time,cProfile,pstats
sys.path.insert(0,'src')
from docket.services.tables.query import describe
def mk(rows,cols):
    columns=[{"id":f"c{i}","name":("Item" if i==0 else f"Metric {i}")} for i in range(cols)]
    rs=[]
    for r in range(rows):
        cells=[{"column_id":"c0","value":f"Item {r}","text":f"Item {r}"}]+[{"column_id":f"c{i}","value":str(r*i),"text":str(r*i)} for i in range(1,cols)]
        rs.append({"cells":cells,"locator":{"row":r},"index":r})
    return {"columns":columns,"rows":rs}
rec={"identity":{"file_name":"x.pdf"}}
for rows,cols in((200,8),(2000,20),(5000,40)):
    t=mk(rows,cols); s=time.perf_counter()
    try: out=describe("T1",rec,t,"q"); 
    except Exception as e: print("err",repr(e)); break
    print(rows,cols,round(time.perf_counter()-s,3),"s chars",len(out))
