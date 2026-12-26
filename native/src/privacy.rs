//! Filter bytes before they enter the shared ring. Never carry the value of a
//! recognized field across reads. Equal-length masks preserve byte cursors.
use zeroize::Zeroize;

#[derive(Default)]
pub struct Filter {
    word: [u8; 24],
    len: usize,
    hidden: bool,
    escape: u8,
    pem: bool,
    marker: u8,
}
impl Filter {
    pub fn scrub(&mut self, data: &mut [u8]) {
        for byte in data {
            let b = byte.to_ascii_lowercase();
            if b == b'\n' {
                self.escape = 0;
                if self.marker != 0 && &self.word[..self.len] == b"key" {
                    self.pem = self.marker == 1;
                }
                self.len = 0;
                self.marker = 0;
                self.hidden = self.pem;
                continue;
            }
            if self.hidden {
                *byte = b'*';
            }
            if self.escape != 0 {
                self.escape = match (self.escape, b) {
                    (1, b'[') => 2,
                    (2, 0x20..=0x3f) => 2,
                    _ => 0,
                };
                continue;
            }
            if b == 27 {
                self.escape = 1;
                continue;
            }
            if b.is_ascii_alphanumeric() {
                if self.hidden && !self.pem {
                    continue;
                }
                if self.len == self.word.len() {
                    self.word.copy_within(1.., 0);
                    self.len -= 1;
                }
                self.word[self.len] = b;
                self.len += 1;
                continue;
            }
            if matches!(b, b'_' | b'-' | b'"' | b'\'') {
                continue;
            }
            let word = &self.word[..self.len];
            match word {
                b"begin" => self.marker = 1,
                b"end" => self.marker = 2,
                b"key" if self.marker != 0 => self.pem = self.marker == 1,
                _ => {}
            }
            if matches!(b, b':' | b'=' | b' ' | b'\t' | b'\r')
                && [
                    b"password".as_slice(),
                    b"passwd",
                    b"apikey",
                    b"secret",
                    b"token",
                    b"authorization",
                    b"bearer",
                    b"cookie",
                    b"accesskey",
                    b"privatekey",
                ]
                .iter()
                .any(|key| word.ends_with(key))
            {
                self.hidden = true;
            }
            self.len = 0;
        }
    }
}
impl Drop for Filter {
    fn drop(&mut self) {
        self.word.zeroize()
    }
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn all_splits() {
        for line in [
            "password=private-value",
            "Authorization: Bearer private-value",
            "CLIENT_SECRET='private-value here'",
            "api_\x1b[31mkey\x1b[0m: private-value",
            r#"{"access_token":"private-value"}"#,
            "Cookie: private-value",
        ] {
            for split in 0..=line.len() {
                let mut v = format!("{line}\nvisible").into_bytes();
                let mut f = Filter::default();
                f.scrub(&mut v[..split]);
                f.scrub(&mut v[split..]);
                let s = String::from_utf8(v).unwrap();
                assert!(!s.contains("private-value"), "{line} at {split}");
                assert!(s.ends_with("visible"));
            }
        }
    }
}
