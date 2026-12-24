//! Reciprocal Rank Fusion, as `knowledge/retrieval/hybrid.py` does it.

use std::collections::HashMap;

const RRF_K: f64 = 60.0;

/// Scores by rank across the lists; ties keep the order of first appearance.
pub fn reciprocal_rank_fusion(lists: &[Vec<String>]) -> Vec<(String, f64)> {
    let mut order: Vec<(String, f64)> = Vec::new();
    let mut position: HashMap<&str, usize> = HashMap::new();
    for list in lists {
        for (rank, id) in list.iter().enumerate() {
            let at = *position.entry(id).or_insert_with(|| {
                order.push((id.clone(), 0.0));
                order.len() - 1
            });
            order[at].1 += 1.0 / (RRF_K + rank as f64 + 1.0);
        }
    }
    order.sort_by(|a, b| b.1.total_cmp(&a.1));
    order
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn ties_keep_first_appearance() {
        let lists = vec![vec!["a".into(), "b".into()], vec!["c".into(), "b".into()]];
        let ids: Vec<String> = reciprocal_rank_fusion(&lists)
            .into_iter()
            .map(|p| p.0)
            .collect();
        assert_eq!(ids, ["b", "a", "c"]);
    }
}
