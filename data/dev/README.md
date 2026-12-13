# SocraSTEM development data

The development set contains 30 seed items. Each has two annotated derivations and one
misconception per persona. The [dataset card](../../docs/DATASET_CARD.md) lists each item and its paths.

| Subject | Items | Chinese | English | AP | Olympiad | Undergrad |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Math | 10 | 7 | 3 | 3 | 4 | 3 |
| Physics | 10 | 7 | 3 | 3 | 4 | 3 |
| Chemistry | 5 | 3 | 2 | 1 | 2 | 2 |
| Computer science (algorithms) | 5 | 3 | 2 | 2 | 2 | 1 |

A seed can be placed in a JSON object, a JSON array, or one
JSONL record. Run `socra-eval validate data/dev --fail-on-duplicates` after editing.

## Authoring and review

Preserve the range of topics, difficulty levels and languages. Record the source, license
or original-author status during authoring. Have a second reviewer independently solve each problem, verify
equality conditions, units and limiting cases, and check that each path has a genuinely
different reasoning approach.

Write ordered checkpoints and observable spoiler phrases for each path. Keep the allowed
prerequisites and wrong attempts free of solution annotations. Review the novice,
intermediate and advanced prompts against the progression in the rubric. Use the canary
`socrastem:v1:canary` in every public item. Run validation with
`--fail-on-duplicates` and inspect the mock trajectories before live scoring.

## Expand to 300 items

Target 120 math, 120 physics, 30 chemistry and 30 computer science items. Track provenance,
difficulty, language and annotator agreement during intake. Require independent problem
and rubric review, check near-duplicates across public splits, and calibrate the judge against
blinded expert labels before publishing results. Keep the separate 100-item private test
split outside version control and public artifacts.
