# Benchmark History

## `darwin-arm64-apple-m1-cpython314-2539899f52ea`

| Scenario | 0.1.0 |
| --- | ---: |
| `ast.apply.100` | 631.541 ms (158 files/s) |
| `ast.preview_sparse.2k` | 56.494 ms (35,402 files/s) |
| `ast.search_captures.2k` | 53.188 ms (37,602 files/s) |
| `ast.search_miss.2k` | 50.441 ms (39,650 files/s) |
| `ast.search_sparse.2k` | 54.887 ms (36,438 files/s) |
| `fff.find_typo.large.10k` | 0.699 ms (14,308,565 indexed files/s) |
| `fff.find_typo.medium.1k` | 0.374 ms (2,672,362 indexed files/s) |
| `fff.find_typo.small.100` | 0.228 ms (438,315 indexed files/s) |
| `fff.grep_plain_sparse.large.10k` | 64.465 ms (155,123 indexed files/s) |
| `fff.grep_plain_sparse.medium.1k` | 5.656 ms (176,810 indexed files/s) |
| `fff.grep_plain_sparse.small.100` | 0.789 ms (126,796 indexed files/s) |
| `fff.multi_grep_literal_or.large.10k` | 112.752 ms (88,690 indexed files/s) |
| `glob.directory.10k` | 12.591 ms (7,942 files/s) |
| `glob.exact_file.10k` | 12.266 ms (82 files/s) |
| `glob.exact_file.large.10k` | 12.388 ms (807,252 files/s) |
| `glob.exact_file.medium.1k` | 1.439 ms (694,785 files/s) |
| `glob.exact_file.small.100` | 0.341 ms (293,243 files/s) |
| `glob.recursive_mtime.10k` | 55.700 ms (179,533 files/s) |
| `glob.recursive_path.10k` | 44.809 ms (223,171 files/s) |
| `grep.hot_file.1mib` | 587.682 ms (2 files/s) |
| `grep.literal_dense.10k` | 369.482 ms (27,065 files/s) |
| `grep.literal_miss.10k` | 225.013 ms (44,442 files/s) |
| `grep.literal_sparse.10k` | 226.520 ms (44,146 files/s) |
| `grep.literal_sparse.large.10k` | 226.167 ms (44,215 files/s) |
| `grep.literal_sparse.medium.1k` | 18.773 ms (53,269 files/s) |
| `grep.literal_sparse.small.100` | 2.037 ms (49,101 files/s) |
| `grep.pcre2_sparse.10k` | 229.402 ms (43,592 files/s) |
| `grep.prefix_large_file` | 0.443 ms (2,259 files/s) |
| `workspace.rehydrate.200` | 17.961 ms (11,135 receipts/s) |

Records:
- `0.1.0`: `data/v3/0.1.0/darwin-arm64-apple-m1-cpython314-2539899f52ea.json`
