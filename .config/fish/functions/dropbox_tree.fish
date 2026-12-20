function dropbox_tree --description 'Copy Dropbox folder structure to clipboard'
    command fd -u -t d . ~/Library/CloudStorage/Dropbox \
                | sort > /tmp/dropbox_tree.txt
    
    if not test -s /tmp/dropbox_tree.txt
        echo "Error: No directories found."
        return 1
    end
    
    pbcopy < /tmp/dropbox_tree.txt
    echo "Copied "(count (cat /tmp/dropbox_tree.txt))" directories."
end
