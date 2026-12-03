function fedit
    if test (count $argv) -ne 1
        echo "Usage: fedit FUNCTION"
        return 1
    end
    
    set -l name $argv[1]
    
    for i in (seq 10)
        if not functions -q $name
            echo "Function not found: $name"
            return 1
        end
        
        set -l file (functions --details $name)
        
        if test -f "$file"
            command $EDITOR "$file"
            return $status
        end
        
        set -l target (functions $name | string match -r --groups-only -- 'alias [^=]+=([A-Za-z_][A-Za-z_0-9]*)')
        
        if test -z "$target"
            echo "No definition file found for: $name"
            return 1
        end
        
        set name $target
    end
    
    echo "Too many alias levels"
    return 1
end
