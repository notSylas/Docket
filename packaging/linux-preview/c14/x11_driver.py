"""Input/screenshot driver restricted to the owned nested display :105."""
import ctypes as C,struct,zlib,time,sys,json
from pathlib import Path
x=C.CDLL('libX11.so.6');xt=C.CDLL('libXtst.so.6')
def sig(lib,n,ret,args):
 f=getattr(lib,n);f.restype=ret;f.argtypes=args;return f
P=C.c_void_p;U=C.c_ulong;I=C.c_int
sig(x,'XOpenDisplay',P,[C.c_char_p]);d=x.XOpenDisplay(b':105');assert d
sig(x,'XDefaultRootWindow',U,[P]);root=x.XDefaultRootWindow(d)
sig(x,'XStringToKeysym',U,[C.c_char_p]);sig(x,'XKeysymToKeycode',C.c_ubyte,[P,U]);sig(x,'XFlush',I,[P]);sig(x,'XSync',I,[P,I])
sig(xt,'XTestFakeKeyEvent',I,[P,C.c_uint,I,U]);sig(xt,'XTestFakeButtonEvent',I,[P,C.c_uint,I,U]);sig(xt,'XTestFakeMotionEvent',I,[P,I,I,I,U])
def key(n,down=True):xt.XTestFakeKeyEvent(d,x.XKeysymToKeycode(d,x.XStringToKeysym(n.encode())),down,0);x.XFlush(d)
def press(n):key(n);key(n,False)
def type_text(s):
 names={' ':'space','?':'question',',':'comma','.':'period','-':'minus',':':'colon'}
 for ch in s:
  shift=ch.isupper() or ch in '?:'
  if shift:key('Shift_L')
  press(names.get(ch,ch.lower()))
  if shift:key('Shift_L',False)
  time.sleep(.012)
def click(a,b):
 xt.XTestFakeMotionEvent(d,-1,a,b,0);xt.XTestFakeButtonEvent(d,1,1,0);xt.XTestFakeButtonEvent(d,1,0,0);x.XFlush(d)
class XImage(C.Structure):
 _fields_=[('width',I),('height',I),('xoffset',I),('format',I),('data',P),('byte_order',I),('bitmap_unit',I),('bitmap_bit_order',I),('bitmap_pad',I),('depth',I),('bytes_per_line',I),('bits_per_pixel',I),('red_mask',U),('green_mask',U),('blue_mask',U)]
sig(x,'XGetImage',C.POINTER(XImage),[P,U,I,I,C.c_uint,C.c_uint,U,I]);sig(x,'XDestroyImage',I,[C.POINTER(XImage)])
def screenshot(path):
 image=x.XGetImage(d,root,0,0,1440,900,0xffffffff,2);assert image
 im=image.contents;assert im.bits_per_pixel==32
 raw=C.string_at(im.data,im.bytes_per_line*im.height);rows=[]
 for y in range(im.height):
  b=raw[y*im.bytes_per_line:y*im.bytes_per_line+im.width*4];rgb=bytearray(im.width*3);rgb[0::3]=b[2::4];rgb[1::3]=b[1::4];rgb[2::3]=b[0::4];rows.append(b'\0'+rgb)
 def chunk(t,b):return struct.pack('>I',len(b))+t+b+struct.pack('>I',zlib.crc32(t+b)&0xffffffff)
 Path(path).write_bytes(b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',im.width,im.height,8,2,0,0,0))+chunk(b'IDAT',zlib.compress(b''.join(rows)))+chunk(b'IEND',b''));x.XDestroyImage(image)
if __name__=='__main__':
 op=sys.argv[1]
 if op=='shot':screenshot(sys.argv[2])
 elif op=='focus':
  window=int(sys.argv[2],0)
  sig(x,'XFetchName',I,[P,U,C.POINTER(C.c_char_p)]);name=C.c_char_p();x.XFetchName(d,window,C.byref(name));assert name.value==b'Docket'
  sig(x,'XSetInputFocus',I,[P,U,I,U]);x.XSetInputFocus(d,window,2,0);x.XFlush(d)
 elif op=='click':click(int(sys.argv[2]),int(sys.argv[3]))
 elif op=='type':type_text(sys.argv[2])
 elif op=='submit':key('Control_L');press('Return');key('Control_L',False)
 elif op=='cancel':key('Control_L');key('Shift_L');press('x');key('Shift_L',False);key('Control_L',False)
