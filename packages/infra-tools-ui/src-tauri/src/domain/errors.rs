use std::fmt;

#[derive(Debug)]
pub enum Error {
    Manifest(String),
    Tool(String),
    Network(String),
    Io(std::io::Error),
}

impl fmt::Display for Error {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Error::Manifest(message) => write!(f, "manifest: {message}"),
            Error::Tool(message) => write!(f, "{message}"),
            Error::Network(message) => write!(f, "network: {message}"),
            Error::Io(error) => write!(f, "{error}"),
        }
    }
}

impl std::error::Error for Error {}

impl From<std::io::Error> for Error {
    fn from(error: std::io::Error) -> Self {
        Error::Io(error)
    }
}

pub type Result<T> = std::result::Result<T, Error>;
