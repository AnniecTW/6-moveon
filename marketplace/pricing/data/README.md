# Pricing data

`stable_pricing_items_v1.csv` contains 1,409 items used for price suggestions and the pricing taxonomy.

- **Source:** [Mercari US MerRec](https://huggingface.co/datasets/mercari-us/merrec)
- **License:** [CC BY-NC 4.0](https://creativecommons.org/licenses/by-nc/4.0/) (attribution required; noncommercial use only)
- **Attribution:** Lichi Li, Zainul Abi Din, Zhen Tan, Sam London, Tianlong Chen, and Ajay Daptardar, ["MerRec: A Large-scale Multipurpose Mercari Dataset for Consumer-to-Consumer Recommendation Systems"](https://doi.org/10.1145/3690624.3709394), KDD 2025.
- **Changes:** Filtered to `buy_comp` events in the Home category from 60 sampled shards, deduplicated by item, mapped to MoveOn categories and item types, and limited to records clear enough for initial modeling.

`price` is the price observed at a `buy_comp` event, not a confirmed final payment. Keep the file's bytes unchanged, including its line endings, because the pricing code records a hash of the file.
