function dl
    set -l url (string trim -- (pbpaste))
    
    if string match -qr '^https://canvas\.uml\.edu/.*/files/[0-9]+' -- "$url"
        set url (string replace -r '[?#].*$' '' -- "$url")
        set url (string replace -r '/download/?$' '' -- "$url")
        
        echo "=== CANVAS DOWNLOAD ==="
        echo "Destination: $PWD"
        open -a "Google Chrome" "$url/download"
    else
        curl -fLJO --no-clobber "$url"
    end
end
