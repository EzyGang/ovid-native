use sha2::{Digest, Sha256};

/// Returns the SHA-256 digest of `contents` as 64 lowercase hexadecimal characters.
#[must_use]
pub fn compute_sha256(contents: &[u8]) -> String {
    const HEX: &[u8; 16] = b"0123456789abcdef";

    let digest = compute_raw_sha256(contents);
    let mut encoded = String::with_capacity(digest.len() * 2);
    for byte in digest {
        encoded.push(HEX[usize::from(byte >> 4)] as char);
        encoded.push(HEX[usize::from(byte & 0x0f)] as char);
    }

    encoded
}

pub(crate) fn compute_raw_sha256(contents: &[u8]) -> [u8; 32] {
    Sha256::digest(contents).into()
}
