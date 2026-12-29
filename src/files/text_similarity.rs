/// The place of a searched text that has the most similar lines.
#[derive(Clone, Copy, Debug, PartialEq)]
pub(super) struct SimilarWindow {
    /// The zero-based index of the first line.
    pub start: usize,
    pub similarity: f64,
    /// Is `false` when another place has the same similarity.
    pub is_unique: bool,
}

/// Finds the most similar place for the lines of `pattern`, with at least the similarity
/// `threshold`.
///
/// Each place has as many lines as `pattern`. The comparison of two texts costs the product of
/// their lengths, so a place whose length alone rules it out gets no comparison.
pub(super) fn find_similar_window(
    lines: &[&str],
    pattern: &str,
    threshold: f64,
) -> Option<SimilarWindow> {
    let line_count = pattern.split('\n').count();
    let pattern = pattern.chars().collect::<Vec<_>>();
    let lengths = lines
        .iter()
        .map(|line| line.chars().count())
        .collect::<Vec<_>>();
    let mut best: Option<SimilarWindow> = None;
    let mut candidate = Vec::new();
    for (start, window) in lines.windows(line_count).enumerate() {
        let required = best.map_or(threshold, |best| best.similarity);
        let length = lengths[start..start + line_count].iter().sum::<usize>() + line_count - 1;
        let least_distance = pattern.len().abs_diff(length);
        if compute_similarity(least_distance, pattern.len(), length) < required {
            continue;
        }

        candidate.clear();
        for (index, line) in window.iter().enumerate() {
            if index > 0 {
                candidate.push('\n');
            }
            candidate.extend(line.chars());
        }
        let distance = compute_levenshtein_distance(&pattern, &candidate);
        let similarity = compute_similarity(distance, pattern.len(), length);
        if similarity < required {
            continue;
        }
        best = Some(match best {
            Some(best) if best.similarity == similarity => SimilarWindow {
                is_unique: false,
                ..best
            },
            _ => SimilarWindow {
                start,
                similarity,
                is_unique: true,
            },
        });
    }
    best
}

fn compute_similarity(distance: usize, left_length: usize, right_length: usize) -> f64 {
    match left_length.max(right_length) {
        0 => 1.0,
        maximum => 1.0 - distance as f64 / maximum as f64,
    }
}

fn compute_levenshtein_distance(left: &[char], right: &[char]) -> usize {
    let mut previous = (0..=right.len()).collect::<Vec<_>>();
    let mut current = vec![0; right.len() + 1];
    for (left_index, left_character) in left.iter().enumerate() {
        current[0] = left_index + 1;
        for (right_index, right_character) in right.iter().enumerate() {
            current[right_index + 1] = (previous[right_index + 1] + 1)
                .min(current[right_index] + 1)
                .min(previous[right_index] + usize::from(left_character != right_character));
        }
        std::mem::swap(&mut previous, &mut current);
    }
    previous[right.len()]
}
