//! A dependency-free canonical Base64 decoder for the host receive probe.
//! The caller uses Go's original decoder for all other Base64 spelling.

const INVALID: u8 = 0xff;
const DIGITS: [u8; 256] = digits();

const fn digits() -> [u8; 256] {
    let mut map = [INVALID; 256];
    let alphabet = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let mut i = 0;
    while i < alphabet.len() {
        map[alphabet[i] as usize] = i as u8;
        i += 1;
    }
    map
}

/// Decode Base64 without reading from, retaining, or allocating a second input.
/// An unsupported spelling returns -1, allowing the caller to use Go's codec.
///
/// # Safety
/// The caller supplies disjoint readable/writable byte slices, valid for the
/// duration of the call. There are no callbacks and no pointers are retained.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn lite_decode_base64(
    src: *const u8,
    src_len: usize,
    dst: *mut u8,
    dst_len: usize,
) -> isize {
    if src_len < 4 || src_len % 4 != 0 {
        return -1;
    }
    let output_len = (src_len / 4) * 3;
    if dst_len < output_len {
        return -1;
    }
    let src = unsafe { core::slice::from_raw_parts(src, src_len) };
    let dst = unsafe { core::slice::from_raw_parts_mut(dst, output_len) };
    let Some((head, last)) = src.split_last_chunk::<4>() else {
        return -1;
    };
    for (in_quad, out_triple) in head.chunks_exact(4).zip(dst.chunks_exact_mut(3)) {
        let a = DIGITS[in_quad[0] as usize];
        let b = DIGITS[in_quad[1] as usize];
        let c = DIGITS[in_quad[2] as usize];
        let d = DIGITS[in_quad[3] as usize];
        if (a | b | c | d) == INVALID {
            return -1;
        }
        out_triple[0] = (a << 2) | (b >> 4);
        out_triple[1] = (b << 4) | (c >> 2);
        out_triple[2] = (c << 6) | d;
    }
    let padding = match (last[2], last[3]) {
        (b'=', b'=') => 2,
        (_, b'=') => 1,
        _ => 0,
    };
    let a = DIGITS[last[0] as usize];
    let b = DIGITS[last[1] as usize];
    let c = if padding < 2 {
        DIGITS[last[2] as usize]
    } else {
        0
    };
    let d = if padding == 0 {
        DIGITS[last[3] as usize]
    } else {
        0
    };
    if (a | b | c | d) == INVALID {
        return -1;
    }
    let end = &mut dst[output_len - 3..];
    end[0] = (a << 2) | (b >> 4);
    end[1] = (b << 4) | (c >> 2);
    end[2] = (c << 6) | d;
    (output_len - padding) as isize
}
