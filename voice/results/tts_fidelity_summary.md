| Pocket model | takes | figures differ (both recognizers) | (one only) | negation differs (both) | repeated phrase (both) |
|---|---|---|---|---|---|
| default | 42 | 0 | 0 | 0 | 0 |
| 7m | 42 | 2 | 1 | 1 | 0 |

## Takes to listen to (both recognizers disagree with the intended figures or negations)
* `samples/fidelity/7m_10_0.wav` ['values_ok']
  - intended: Send Invoice two zero two four zero three dot P D F before ten oh five A M
  - small.en: send invoice to 02403.pdf before 10 o' 5 a.m.
  - large-v3-turbo: send invoice to 02403.pdf before 10:05 a.m.
* `samples/fidelity/7m_10_1.wav` ['values_ok']
  - intended: Send Invoice two zero two four zero three dot P D F before ten oh five A M
  - small.en: send invoice to 02403.pdfaf before 10.05 a.m.
  - large-v3-turbo: Send invoice to 02403.pdf before 10:05 a.m.
* `samples/fidelity/7m_13_0.wav` ['negation_ok']
  - intended: Neither the G S T I N nor the P A N was verified.
  - small.en: Neither the GSTIN or the PIN was verified.
  - large-v3-turbo: and neither the G-S-T-I-N or the P-A-N was verified.
