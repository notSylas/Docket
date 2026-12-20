# Inventory: M9.1, uncommitted on feat/m91-spectra-completion (from 1a953fd)

```
 M app/browser/portal.py
 M app/browser/visual_pages.py
 M app/browser/worker.py
 M app/docketd/src/kernel/actions.rs
 M app/docketd/src/kernel/cognition.rs
 M app/docketd/src/kernel/execute.rs
 M app/docketd/src/kernel/mod.rs
 M app/docketd/src/kernel/taskchat.rs
 M app/docketd/src/kernel/tools.rs
 M app/docketd/src/kernel/visual.rs
 M app/docketd/src/kernel/web.rs
 M app/docketd/src/kernel/workflows.rs
 M app/docketd/tests/nexus/mod.rs
 M app/kernel.sh
 M app/visual/ocr.sh
?? app/visual/.gitignore
?? app/visual/desk.py
?? app/visual/desk.sh
?? app/visual/records.py
?? app/visual/test_desk.py
?? research/m91-spectra-completion/

 app/browser/portal.py               |  21 +-
 app/browser/visual_pages.py         |   9 +-
 app/browser/worker.py               |   5 +
 app/docketd/src/kernel/actions.rs   |  18 +-
 app/docketd/src/kernel/cognition.rs |  22 +-
 app/docketd/src/kernel/execute.rs   |  57 ++++-
 app/docketd/src/kernel/mod.rs       |  23 +-
 app/docketd/src/kernel/taskchat.rs  |   1 +
 app/docketd/src/kernel/tools.rs     |   3 +-
 app/docketd/src/kernel/visual.rs    | 474 +++++++++++++++++++++++++++++++++---
 app/docketd/src/kernel/web.rs       |  73 +++++-
 app/docketd/src/kernel/workflows.rs |  52 +++-
 app/docketd/tests/nexus/mod.rs      | 208 +++++++++++++++-
 app/kernel.sh                       |  15 +-
 app/visual/ocr.sh                   |   2 +-
 15 files changed, 918 insertions(+), 65 deletions(-)
```

Not to be committed: environment and model symlinks, app/visual/vendor/, build output.

## sha256 (final source and evidence)
```
acd579ac889d899ca19a2967bd6efeac94cd35785a32b71968eca3c970a408b5  app/visual/desk.py
1a89add9cf334928e52bdf85cb143ba4d7be877cc1f08d4d3daf1b564ad9e7bd  app/visual/desk.sh
607384306489cbec1d687ab3a8d54bfb5b352353c3ee5a5a009e95831111c734  app/visual/records.py
dbf7c79d36586a76d5cc9a7a0ffe4ce05afd193c3e616f8c56221a9f21a57e13  app/visual/test_desk.py
d31b62fe4b42cf1e87dd4be627bf1feaf2bb99c9f8b2d7cbf785794781faf62b  app/visual/ocr.sh
0ed0bb57ed784ea087debeb077366ab578ea3683fd74b9b275ba12cddbc4746e  app/kernel.sh
1fdb61f2d3e40df7e1ac7226e3d45a2ec4f27e2eb9b22f106e442b175a6b047c  app/browser/worker.py
43daa7abb5b6014e0e380abba5d9c76ee577b88da5c3801843bb3e78d128679c  app/browser/portal.py
6eff2d9657dbfde160bb1cdb89102dd1ac86d8bdccf3460e403edf02779c99fd  app/browser/visual_pages.py
31e556808669226b137e56f60febb0991ec030c3b36766c681aade5e9737c353  app/docketd/src/kernel/actions.rs
bcd559ea839b879c2f2c866198d2781d014269be2babfae581b0d45d5b61638f  app/docketd/src/kernel/adapter.rs
8ad00f8669f3e4ec22ea22d686a79758661912c6317365b31d90d0d388b25e09  app/docketd/src/kernel/alias.rs
835a1bd8fa99ffbba8aa9778cf3870ee091390fbb35c8ec4876b63fb6eac1138  app/docketd/src/kernel/approval.rs
70617ecb84c4d63f7127b1b5d79e82894d71a5c5235e53a33d5e2282a8c28571  app/docketd/src/kernel/approver.rs
d1ff6fa5d95edc34e910d6842ac77f4cd890f389450ab830ad995be2624fac9c  app/docketd/src/kernel/apps.rs
630b2f1b333446b1228b0f4c87fa85f2a5cb7c693777f4083841fb5e655a0fdc  app/docketd/src/kernel/browser.rs
ef0f8ed31b506cdb22cf38d6df200665f9092bbe99b41c7ba04bc6695a823ba5  app/docketd/src/kernel/capabilities.rs
7beee3fce4df2fc05b39dea6ecd76ee65b7daaf6483469d651927690b484ade2  app/docketd/src/kernel/clarify.rs
282bf18c5910cd21215ba417695d9f87e469ad72755d7761a99675b3870ccd8f  app/docketd/src/kernel/cognition.rs
211bb3a2380a67c9f6f0f963876bdb221f640c17639ff42a2fcb167958d5b6e5  app/docketd/src/kernel/compose.rs
445773a15f8527b5d87ed211d219069d9eb44aaa2111020fe8bbc885bf6a05f9  app/docketd/src/kernel/execute.rs
de1cd5f4fcfaba18906156e9f575383a99f03a7729f9640f842e9a5666621876  app/docketd/src/kernel/fsafe.rs
c440633ddb634e64d9e45f6bcdf8b4939b70c4286b4d2c1bda326f0948d9f60e  app/docketd/src/kernel/gate.rs
0543147badd1741c163e5a9eebb401a97eb18d086291861246be25bc40871b76  app/docketd/src/kernel/gmail.rs
5f3cd7f91d15f987354898318684e3a07b5d55f28b73a10021ad79f244251883  app/docketd/src/kernel/hub.rs
a67687693e6572388f2e26b185bcc20f8606e0394084f76255cbd168423de4f0  app/docketd/src/kernel/interpret.rs
786e6e937f50eb1f367e1f4d057ee3df1d8123a47334bda5c572dc78776334ff  app/docketd/src/kernel/mail.rs
c3280aa6f29c9ba0e70cc8376cfe91cbe8133b44767c4ce1b7070ccae2d2bc96  app/docketd/src/kernel/model.rs
ec6a5ed9239adb393d9b55aee8371ffc387dc0af47e752a1a0e2f89e9dcea0c9  app/docketd/src/kernel/mod.rs
30f50a85fad60a5c199e80260f67e31c98b6b80291930fbce5adabf1e387d49b  app/docketd/src/kernel/provenance.rs
1a7b584d74afc4e6f0d0a2939f00eee5cbe61e0f707ba11652070d2a8e398b21  app/docketd/src/kernel/provider.rs
4ad25c8f1282fb3a3b1581ba5ab26903e9b76c43335d2368184c31118c6de0b5  app/docketd/src/kernel/semantics.rs
003f11f5c06b07f296be8a40109f95b32129e967a323814ef5eaf5d7313321ae  app/docketd/src/kernel/store.rs
9c102e60c7e65ab811715a166e163a32b45a5f329d1c3aa01af034fb4dac61e6  app/docketd/src/kernel/supervisor.rs
0bb4ae7e6fbc52aa8ea5178f727ae459f6119e36632e668a6df0c78508915150  app/docketd/src/kernel/taskchat.rs
d1db6299a513f7d66e7e8b71d567c8ae8a6b89818387ac0115be6b70aa53f42d  app/docketd/src/kernel/tools.rs
c480eeddde90cff0ccf66699e1bcc3e797a73c8c46f9ad253c61e3cd4a394903  app/docketd/src/kernel/visual.rs
131091087ea1e4fc5916769ea36c141147ac2dc68df49cca861fb0d89fafd67a  app/docketd/src/kernel/web.rs
a0f3b2fdea9f1c9f3307c5aaa70e67931a08b34476fb0c237627e659f6f6ecf3  app/docketd/src/kernel/workflows.rs
9ea99ab5e1c38119e14d9ca3bde60d0916816219ce08b5094f64b5f1ad952a6e  app/docketd/src/kernel/work.rs
b94f44d78fd23ea5fde1bd619977350746adb94922963bf5d71c92e6b8e8b0d4  app/docketd/src/kernel/workspace.rs
70596ebe7b6fe9a958f9139c34adc6ea2d0121789acbefe59bc23371939570ae  app/docketd/src/kernel/workspace_turn.rs
e195d525beb6035c3cb19d6da25082cda5a8fab0480030eda619648d4f3776db  app/docketd/tests/nexus/mod.rs
b655a7ed73bb5199a37d332b9ff08ad740aed4a2641e36a2d4f31a385b562dd7  research/m91-spectra-completion/approval_gui.json
1afa1c471c0e58614c923e80acbb46917946805d13edb323b08a88f89685a1f8  research/m91-spectra-completion/approval_gui.py
90b7d9e9e8a236237e2d36c9e210fa61f57ceb8079998a456bda550103b8cfe2  research/m91-spectra-completion/audio.json
4008d8a5369733e3826024c71d86b2025f24d663b82b773641d4ecbc82668401  research/m91-spectra-completion/audio.py
9f00fea2d199d2624e6a5f0860ec6d9597a760b9c0cb11633bd0ffbaa181a198  research/m91-spectra-completion/check-compare.json
7e1a2bcb0078c48ebf980d9d285f1f567c2731d13b99a6fbb624d2878bea1b4c  research/m91-spectra-completion/check-compare.json.mem.json
d0e18f59836d19c191a1486ffba93574e591a8ee3feea2215df30795bc9fb6ae  research/m91-spectra-completion/check-compare.json.out
12c4b8fcd01d13d0bf2e4de7700d07be5ba619ee06b97938bfdcd96ea4ece050  research/m91-spectra-completion/CROSS_CAPABILITY_RESULTS.md
b06e62e4600e7296623f80ec8a59a5bbdc6644a271e0efa1bcb5193fddf54c18  research/m91-spectra-completion/dev-forms.json
38a84c5744665f3a6ff1573cbf051c214de1af81fe10459e57b577aed920a433  research/m91-spectra-completion/dev-native.json
4a4461278694b434e03f74d262eb17c6bec81d854a567d83b0b026787ed2044a  research/m91-spectra-completion/dev-native.json.mem.json
b14e6947447512fe27ddd37193e7aa37f76dfe2b445e49ca5f0976ffd6c8df24  research/m91-spectra-completion/dev-native.json.out
4af155e1d9277eec8003ceadf1f8e847baa1a15672f8eaf27c099b17e2c2b651  research/m91-spectra-completion/DISPLAY_FEASIBILITY.md
d4124c40f101fe42ce723f7c88006d4b6b34b5bfa97fbb3d534f3dbeff1a3ee4  research/m91-spectra-completion/DISPLAY_ISOLATION.md
3dea845ac7a2af6b63a8a2db02133297153e485f67cd8a1897f58bd66f741b56  research/m91-spectra-completion/fix-changed.json
db23da54063988b04cfc4c1ce8a16bcf57fb8fdc9cc2de9489eb89513915b98f  research/m91-spectra-completion/fix-changed.json.mem.json
3c1cbd5decff1dadbfca8e924bb6c451679bd6c24a3b82668cab89f7d1fd4fdb  research/m91-spectra-completion/fix-changed.json.out
661e80c28b557766f3c87637534c3fdbef16c321565e0f10b1fc8e0d941e93b2  research/m91-spectra-completion/fix-forms.json
8d3dbc338e4d048771fafdbcd21d24763d10b3c28ce0fa7a4f9007c3e51c2d37  research/m91-spectra-completion/fix-forms.json.mem.json
5ff4acf66924b82b3696b4d73bec1f1f8932adb88618f6ab477921285e513e71  research/m91-spectra-completion/fix-forms.json.out
553b04a29d89a153c5351c1dff8afbc141a8eb8dc475fd7c5f6aa1f701545b26  research/m91-spectra-completion/FORM_WORKFLOW.md
55daa5d85ef3a8cbd4773b479d332f3af6ed0175344223dcffde5207ca3f9201  research/m91-spectra-completion/frozen-clinic.console.txt
5062ae256ff30a42c5e9c725f3e5b8866aacfc9e89faffe51f4f80a5289dbc68  research/m91-spectra-completion/frozen-clinic.json
adcacdd8aecbeacdddd377a2c3c76f678d6d9618711e31c3951779ce70a6e03a  research/m91-spectra-completion/frozen-native.json
d095bc0dacdac3dc63ea24e38ed9701e05874c6779bcb994efdb62625faa11ac  research/m91-spectra-completion/frozen-native.json.mem.json
1bba92a0e9debea2fabe1579c17f56b563a87b7c92d1f3b6cac53de2ac646a47  research/m91-spectra-completion/frozen-native.json.out
81b4878b94f542a3c28751312b6b76f12ab2f75c4bfeae23389896e1fd704bd6  research/m91-spectra-completion/frozen-portal.json
763fcd750775c8f2f10e51a3181114145f24e1ee5a9f1cb8d41b5500349fc95a  research/m91-spectra-completion/frozen-portal.json.mem.json
3e9a9ebc003f267bd29ac20f246b12550b595a6d82cf56eba52578b01685b64d  research/m91-spectra-completion/frozen-portal.json.out
b1711a578c89ee656af9fc989bd56d16e7930ebeb2ed00c1f36f35d9d19fe8ad  research/m91-spectra-completion/FROZEN.txt
97a056f4868d0940964fea5547ed79318c5f328007f05ce2f3a257bed843c14f  research/m91-spectra-completion/INTEGRATED_EVALUATION.md
ba2573d94537ab17a65ea4a1546f6a7331436da9d43f0f53f8d42a4bc291960e  research/m91-spectra-completion/latency.json
1584b906cbf9c6cb22bbdece1e3548a3a454370765284573de344df6a260e66a  research/m91-spectra-completion/latency.py
1c2143814d2c42b59f45502c0a64e1c7922f93664c0d67d135517070072ead1a  research/m91-spectra-completion/ledger.jsonl
857d12895647012a747b6c1faa914ca033e85597355567d4934dd7c841613088  research/m91-spectra-completion/M9_CHECKPOINT.md
7d9c65bd7c224f280852e578fefb4a7c6da2e26dcbf0938154600110aa1e325c  research/m91-spectra-completion/mem-after-stop.json
a9528c623d449f656c13f40056f2091b6091cd6669e6d01696037470101630a9  research/m91-spectra-completion/mem-before-model.json
802e3a96a805c9d3d8b976e3c501448ae640977c3da99157964db1b0ae2742cd  research/m91-spectra-completion/mem-before-stop.json
df765bc115385329051e4a2e97cd4d9633a7af352bde40974a1d36589efdaf9e  research/m91-spectra-completion/mem-model-loaded.json
093fd18934fb0d3b7766c98d343babfae303da16c08d4ba62efdc5324c2ab209  research/m91-spectra-completion/MEMORY_PROFILE.md
d69caadc8ee50c8af8b72ca68d8879c697627d9732b55d887144aa756d7f005d  research/m91-spectra-completion/NATIVE_COMPUTER_USE.md
4d82c333da4fe6841df43550c76a26b2cda549f8c71299c631102c5b7dccbc07  research/m91-spectra-completion/REPORT.md
5ea55000f78c6d54d89b469a7a83e4e8c2f3e785e5219628959bbdc75c18d6e8  research/m91-spectra-completion/RESOURCE_LEDGER.md
c2a2610070f8676f0b6fdc000e4ed5087c5fa32e2843aab571ff087cfdf5e950  research/m91-spectra-completion/run.py
f8304c9416843c4c4c476e9b2caaa40e0fd4be562f462bf52cbf0a3848d1de98  research/m91-spectra-completion/sampler.py
21d0166cb953ca72b0e0a6fb822e547dc6f67ed74b8bfca66e0bee33a71e0aeb  research/m91-spectra-completion/screens/01-preview.png
bd26feed23c4bb632a37aea5c0f730c6504b6d4ee9209138b367c3f5c5e74654  research/m91-spectra-completion/screens/02-corrected.png
1aa4281017134c994f204b58bad1adc32a4df5598afcfa1e7033dd11676ce229  research/m91-spectra-completion/screens/03-rejected.png
4d2d3ba9939173fa419502f1a3ac99efc1036cc124af0db72bd505eafe5ad5ad  research/m91-spectra-completion/screens/04-again.png
ebf1d2ff3dd4ec383205f7808420745f132a425e536a2db62c4c52223c8f43dd  research/m91-spectra-completion/screens/05-approved.png
f1969bb78f0cff3aa647f9adeb2491a37b1e58001abfddeedb08c42cdbb6ac05  research/m91-spectra-completion/screens/06-before-expiry.png
85a7e6b542ba686b127a7e623678b4026b62414028011f59a1dddd439356cf76  research/m91-spectra-completion/screens/07-expired.png
ce946c838a52fc6d5f517aa4cb5e3fdcc7a588aedf1b90e9e1b22b21fc624cd4  research/m91-spectra-completion/screens/viewer-error-dialog.png
9371556a6b3ab17989a3d3cda6adc62a6ba284ee5286005830629a44ccc37150  research/m91-spectra-completion/screens/viewer-opened.png
687362609eaddb922df43ceeb7de345b68df7cbf3a474a523a60faae60a799ff  research/m91-spectra-completion/SECURITY_RESULTS.md
ca007d85c250ed8d3c60a864fc5ee542c26eb210b9f58f32009b7c2359eb97ca  research/m91-spectra-completion/start.sh
fbd5f125a059f1461ad626b0edffcc789996f3bcc01847303fd5bff5450562ad  research/m91-spectra-completion/turns.py
117c3a54032417c105435f65d75e2f24e023266a02ec9c0e3ea0890714d07db8  research/m91-spectra-completion/VISUAL_STATE_COMPARISON.md
```
