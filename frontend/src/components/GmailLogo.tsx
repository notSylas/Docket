// Google's own Gmail product icon, byte for byte as Google serves it
// (https://www.gstatic.com/images/branding/product/2x/gmail_2020q4_48dp.png). It is Google's trademark: their brand
// rules require their permission to use a product icon, which has to be obtained before this is distributed.
import logo from '../theme/gmail.png';

export const GmailLogo = ({ size = 24 }: { size?: number }) => <img className="gmail-logo" src={logo} width={size} height={size} alt="" />;
