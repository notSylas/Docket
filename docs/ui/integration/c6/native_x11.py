"""C6 review-only X11 window controls. Operates only on the selected Docket window."""
import ctypes as C, ctypes.util, time
from pathlib import Path
from PIL import ImageGrab
x=C.CDLL(ctypes.util.find_library('X11')); xt=C.CDLL(ctypes.util.find_library('Xtst'))
x.XOpenDisplay.restype=C.c_void_p
x.XOpenDisplay.argtypes=[C.c_char_p]
d=x.XOpenDisplay(None)
if not d: raise RuntimeError('X11 display unavailable')
for name,args in {'XDefaultRootWindow':[C.c_void_p], 'XFlush':[C.c_void_p], 'XSync':[C.c_void_p,C.c_int], 'XMapRaised':[C.c_void_p,C.c_ulong], 'XSetInputFocus':[C.c_void_p,C.c_ulong,C.c_int,C.c_ulong], 'XMoveResizeWindow':[C.c_void_p,C.c_ulong,C.c_int,C.c_int,C.c_uint,C.c_uint], 'XKeysymToKeycode':[C.c_void_p,C.c_ulong]}.items():
 getattr(x,name).argtypes=args
x.XStringToKeysym.argtypes=[C.c_char_p]; x.XStringToKeysym.restype=C.c_ulong
xt.XTestFakeKeyEvent.argtypes=[C.c_void_p,C.c_uint,C.c_int,C.c_ulong]
xt.XTestFakeMotionEvent.argtypes=[C.c_void_p,C.c_int,C.c_int,C.c_int,C.c_ulong]
xt.XTestFakeButtonEvent.argtypes=[C.c_void_p,C.c_uint,C.c_int,C.c_ulong]
x.XQueryTree.argtypes=[C.c_void_p,C.c_ulong,C.POINTER(C.c_ulong),C.POINTER(C.c_ulong),C.POINTER(C.POINTER(C.c_ulong)),C.POINTER(C.c_uint)]
x.XFetchName.argtypes=[C.c_void_p,C.c_ulong,C.POINTER(C.c_char_p)]
x.XFree.argtypes=[C.c_void_p]
root=x.XDefaultRootWindow(d)
def windows(w=root):
 r=C.c_ulong(); p=C.c_ulong(); arr=C.POINTER(C.c_ulong)(); n=C.c_uint()
 x.XQueryTree(d,w,C.byref(r),C.byref(p),C.byref(arr),C.byref(n))
 ids=[arr[i] for i in range(n.value)]
 if arr: x.XFree(arr)
 for i in ids:
  title=C.c_char_p();x.XFetchName(d,i,C.byref(title)); name=title.value.decode(errors='replace') if title.value else ''
  if title: x.XFree(title)
  if name=='Docket': yield i
  yield from windows(i)
def window():
 pid=int(Path('/tmp/docket-c6-native/app.pid').read_text())
 x.XInternAtom.argtypes=[C.c_void_p,C.c_char_p,C.c_int];x.XInternAtom.restype=C.c_ulong
 x.XGetWindowProperty.argtypes=[C.c_void_p,C.c_ulong,C.c_ulong,C.c_long,C.c_long,C.c_int,C.c_ulong,C.POINTER(C.c_ulong),C.POINTER(C.c_int),C.POINTER(C.c_ulong),C.POINTER(C.c_ulong),C.POINTER(C.POINTER(C.c_ubyte))]
 def owned(i):
  typ=C.c_ulong();fmt=C.c_int();n=C.c_ulong();remain=C.c_ulong();data=C.POINTER(C.c_ubyte)()
  x.XGetWindowProperty(d,i,x.XInternAtom(d,b'_NET_WM_PID',False),0,1,False,6,C.byref(typ),C.byref(fmt),C.byref(n),C.byref(remain),C.byref(data))
  val=C.cast(data,C.POINTER(C.c_ulong))[0] if n.value else 0
  if data:x.XFree(data)
  return val==pid
 ids=[i for i in windows() if owned(i)]; assert len(ids)==1,ids
 return ids[0]
def settle(): x.XSync(d,False);time.sleep(.35)
class ClientMessage(C.Structure):
 _fields_=[('type',C.c_int),('serial',C.c_ulong),('send_event',C.c_int),('display',C.c_void_p),('window',C.c_ulong),('message_type',C.c_ulong),('format',C.c_int),('data',C.c_long*5)]
def restore(i):
 x.XSendEvent.argtypes=[C.c_void_p,C.c_ulong,C.c_int,C.c_long,C.c_void_p]
 event=ClientMessage(33,0,True,d,i,x.XInternAtom(d,b'_NET_WM_STATE',False),32,(C.c_long*5)(0,x.XInternAtom(d,b'_NET_WM_STATE_FULLSCREEN',False),0,1,0))
 x.XSendEvent(d,root,False,(1<<20)|(1<<19),C.byref(event));settle()
def size(w,h):
 i=window(); restore(i); x.XMapRaised(d,i); x.XMoveResizeWindow(d,i,0,0,w,h);x.XSetInputFocus(d,i,1,0);settle()
def focus():
 i=window();x.XMapRaised(d,i);x.XSetInputFocus(d,i,1,0);settle()
 x.XGetInputFocus.argtypes=[C.c_void_p,C.POINTER(C.c_ulong),C.POINTER(C.c_int)]
 focused=C.c_ulong();revert=C.c_int();x.XGetInputFocus(d,C.byref(focused),C.byref(revert))
 assert focused.value==i,('Refusing input outside owned window',focused.value,i)
def key(name,mods=()):
 focus()
 codes=[x.XKeysymToKeycode(d,x.XStringToKeysym(s.encode())) for s in [*mods,name]]
 for c in codes: xt.XTestFakeKeyEvent(d,c,1,0)
 for c in reversed(codes): xt.XTestFakeKeyEvent(d,c,0,0)
 settle()
def text(s):
 for c in s:
  if c=='\n':key('Return');continue
  shift=c.isupper() or c in ':_'
  base={':':'semicolon','_':'minus',' ':'space'}.get(c,c.lower())
  key(base,('Shift_L',) if shift else ())
def click(px,py,button=1):
 focus()
 xt.XTestFakeMotionEvent(d,-1,px,py,0);xt.XTestFakeButtonEvent(d,button,1,0);xt.XTestFakeButtonEvent(d,button,0,0);settle()
def shot(name,w,h):
 size(w,h);focus();time.sleep(.7)
 # Window client positioned at origin by XMoveResizeWindow; find actual origin.
 xx=C.c_int(); yy=C.c_int(); child=C.c_ulong()
 x.XTranslateCoordinates.argtypes=[C.c_void_p,C.c_ulong,C.c_ulong,C.c_int,C.c_int,C.POINTER(C.c_int),C.POINTER(C.c_int),C.POINTER(C.c_ulong)]
 x.XTranslateCoordinates(d,window(),root,0,0,C.byref(xx),C.byref(yy),C.byref(child))
 import subprocess,re,json
 geometry=subprocess.check_output(['xwininfo','-id',str(window())]).decode()
 actual=[int(re.search(r'Width: (\d+)',geometry)[1]),int(re.search(r'Height: (\d+)',geometry)[1])]
 assert actual==[w,h],(name,actual,[w,h])
 with (Path(__file__).parent/'geometry.jsonl').open('a') as log:log.write(json.dumps({'capture':name,'actual':actual,'origin':[xx.value,yy.value]})+'\n')
 out=Path(__file__).parent/'screenshots';out.mkdir(exist_ok=True)
 ImageGrab.grab(bbox=(xx.value,yy.value,xx.value+w,yy.value+h)).save(out/(name+'.png'))
 print(name,xx.value,yy.value,w,h)
if __name__=='__main__':
 import sys
 if sys.argv[1]=='shot':shot(sys.argv[2],int(sys.argv[3]),int(sys.argv[4]))
 elif sys.argv[1]=='key':key(sys.argv[2],sys.argv[3:])
 elif sys.argv[1]=='text':text(sys.argv[2])
 elif sys.argv[1]=='click':click(*map(int,sys.argv[2:]))

def local_click(px,py,button=1):
 xx=C.c_int();yy=C.c_int();child=C.c_ulong()
 x.XTranslateCoordinates.argtypes=[C.c_void_p,C.c_ulong,C.c_ulong,C.c_int,C.c_int,C.POINTER(C.c_int),C.POINTER(C.c_int),C.POINTER(C.c_ulong)]
 x.XTranslateCoordinates(d,window(),root,0,0,C.byref(xx),C.byref(yy),C.byref(child))
 click(xx.value+px,yy.value+py,button)
def focus_question():
 key('k',('Control_L',));text('focus');key('Return')
def draft(s):
 focus_question();key('a',('Control_L',));text(s)
def ask(s):
 draft(s);key('Return',('Control_L',))
