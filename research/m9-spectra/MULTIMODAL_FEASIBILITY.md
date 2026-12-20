# Multimodal feasibility (Qwen4-35B-A3B IQ3_XXS, llama.cpp 6e57182)

- Projector `mmproj-Qwen4-35B-A3B-BF16.gguf` (902,822,048 bytes, sha256 93d26db1…) was already on disk. **No downloads in M9.**
- `llama.cpp --mmproj` works; `/props` reports vision. The provider now converts Ollama `images` to OpenAI content parts.
- llama.cpp warns that Qwen-VL wants at least 1024 image tokens for grounding; the default here gave about 855 prompt tokens per picture. Pixel grounding by the model was not used and not measured.

Development comparison, 8 questions on actual fixture screenshots (`perception.json`, exposed data):

| input to the model | correct by script | correct by hand | notes |
|---|---|---|---|
| picture (native multimodal) | 7/8 | 8/8 | about 0.5–1.8 s |
| OCR text only | 4/8 | 5/8 | mismatched chart labels and values twice; cannot see highlight colour |
| structured page data alone | — | 2 of 6 fact questions had the needed facts | pixels carry the rest (OCR text had 6/6) |

OCR-assisted answers are text interpretation, not multimodal inference, and are labelled so in the product.
Qwen3.5:9B vision was not tested. Production defaults are unchanged.
