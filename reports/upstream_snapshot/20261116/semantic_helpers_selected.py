"""Only the original pure extraction helpers; no unrelated service integrations."""
import re

def detect_date_format_from_sample(samples):
    """
    Enhanced version that validates if the parsed dates are valid.
    """
    from datetime import datetime
    
    if not samples:
        return None
    
    if "-" in samples[0]:
        format_candidates = [
            ('%Y-%m-%d', 'yyyy-mm-dd'),
            ('%m-%d-%Y', 'mm-dd-yyyy'),
            ('%d-%m-%Y', 'dd-mm-yyyy')
        ]
    elif "/" in samples[0]:
        format_candidates = [
            ('%Y/%m/%d', 'yyyy/mm/dd'),
            ('%m/%d/%Y', 'mm/dd/yyyy'),
            ('%d/%m/%Y', 'dd/mm/yyyy'),
            ('%d/%b/%Y', 'd/mmm/yyyy'),
            ('%b/%d/%Y', 'mmm/d/yyyy')
        ]
    elif "." in samples[0]:
        format_candidates = [
            ('%Y.%m.%d', 'yyyy.mm.dd'),
            ('%m.%d.%Y', 'mm.dd.yyyy'),
            ('%d.%m.%Y', 'dd.mm.yyyy')
        ]
    elif " " in samples[0]:
        format_candidates = [
            ('%b %d, %Y', 'mmm d, yyyy'),
            ('%d %b %Y', 'd mmm yyyy'),
            ('%b %d %Y', 'mmm d yyyy')
        ]
    else:
        return None
    
    count=0
    for date_format, format_str in format_candidates:
        try:
            # Try to parse all samples with this format
            parsed_dates = []
            for sample in samples:
                parsed = datetime.strptime(sample, date_format)
                parsed_dates.append(parsed)
                count=count+1
            
            # If more than 10 
            if count>=10 or count==len(samples):
                return format_str
        except ValueError:
            continue
    
    return None

def get_ai_name(language, name):
    
    result={}
    if name is not None:
        name=name.strip()
        if "\t" in name:
            name=name.replace("\t", "")
        
        ai_name=name
        #remove ()
        start_pos=ai_name.find("(") #chinese (
        if start_pos<0:
            start_pos=ai_name.find("（")
            
        if start_pos>=0:
            end_pos=matchedBracketPos(ai_name, start_pos)
            if end_pos>start_pos:
                if start_pos==0:
                    ai_name= ai_name[1:end_pos]
                else:
                    ai_name=ai_name[:start_pos]
            else:
                ai_name=ai_name[:start_pos]
        
        if language.lower()=='chinese':
            pattern = r'[_{}[\]()<>=\-+*/\\|;,:，。！？！!.]' 
            match=re.search(pattern, ai_name)
            if match:
                position = match.start()
                if position >1: #remove char after special char
                   ai_name=ai_name[:position] 
                   
            #replace space in Chinese
            ai_name=ai_name.replace(" ", "")
            if ai_name.endswith("表"):
                ai_name=ai_name[:-1]
            
            money_units=["元", "万元", "亿元", "美元","欧元","日元"]
            for money_unit in money_units:
                if name.endswith("（"+money_unit+"）") or name.endswith("("+money_unit+")") or name.endswith("_"+money_unit):
                    result["ai_type"]="money"
                    result["property"]="measure"
                    result["unit"]=money_unit
                    if money_unit in ["万元"]:
                        result["num"]=10000
                        result["num_level"]="万"
                        result["num_decimal"]=4
                    elif money_unit in ["亿元"]:
                        result["num"]=100000000
                        result["num_level"]="亿"
                        result["num_decimal"]=4
                    else:
                        result["num_decimal"]=2
            
        elif language.lower()=='english':
            pattern = r'[{}[\]()<>=\-+*/\\|;,:!.]' 
            match=re.search(pattern, ai_name)
            if match:
                position = match.start()
                if position >1: #remove char after special char
                   ai_name=ai_name[:position] 
            
            ai_name=ai_name.strip()
            # Remove "table" suffix case-insensitively
            if ai_name.lower().endswith(" table"):
                ai_name=ai_name[:-6]
            elif ai_name.lower().endswith("table") and len(ai_name) > 5:
                ai_name=ai_name[:-5]
            
            #parse unit
            money_units=["$", "USD", "EUR", "GBP", "CAN", "JPY", "US$"]
            for money_unit in money_units:
                if name.endswith("("+money_unit+")") or name.endswith("_"+money_unit):
                    result["ai_type"]="money"
                    result["property"]="measure"
                    result["unit"]=money_unit
                    result["num_decimal"]=2
            
            #time
            units=["y", "year", "m", "month", "d", "day", "h", "hour", "m", "min","minute","s", "sec", "second"]
            #weigh
            units=units+['lb', 'oz']
            #length
            units=units+['mile', 'km', 'm','cm']
            
            for unit in units:
                if name.endswith("("+unit+")") or name.endswith("_"+unit):
                    result["property"]="measure"
                    #if time_unit=="y":
                    #    result["unit"]="year"
                   
                    result["unit"]=unit
                    result["num_decimal"]=2
            
        result["ai_name"]=ai_name
                    
    return result

def is_likely_phrase(phrase: str) -> bool:

    """Check if text looks like a real phrase, not code/gibberish"""
    
    if not isinstance(phrase, str):
        return False, None, None
    
    # Remove whitespace for analysis
    cleaned = phrase.strip()
    
    # Too short or too long?
    if len(cleaned) < 2 or len(cleaned) > 50:
        return False, None, None
        
    # Check for patterns common in code
    code_patterns = [
        r'[{}[\]()<>]',           # Brackets
        r'[=\+*/\\|]',          # Operators
        r'[;,:]',                 # Punctuation often in code
        r'[0-9]{4,}',             # Long number sequences
        r'[A-Z]{4,}',             # All caps (excluding acronyms)
        r'[a-z0-9]{20,}',         # Long alphanumeric without spaces
    ]
    
    for pattern in code_patterns:
        if re.search(pattern, cleaned):
            return False, None, None
            
    if "-" in cleaned: #south are - N1
        parts=cleaned.split("-")
        if parts[0].strip().isdigit() or parts[1].strip().isdigit():
            return False, None, None
    
    # Check for mix of Chinese and English (natural for bilingual)
    #has_chinese = bool(re.search(r'[\u4e00-\u9fff]', cleaned))
    has_chinese = string_has_chinese(cleaned)
    has_english = bool(re.search(r'[a-zA-Z]', cleaned))
    has_spaces = ' ' in cleaned
    
    # Valid phrases usually have spaces or are Chinese
    if has_english and not has_spaces and len(cleaned) > 15:
        return False, has_english, has_chinese  # Long English without spaces = likely code
    
    # Check vowel-to-consonant ratio for English text
    if has_english and not has_chinese:
        vowels = len(re.findall(r'[aeiouAEIOU]', cleaned))
        consonants = len(re.findall(r'[bcdfghjklmnpqrstvwxyzBCDFGHJKLMNPQRSTVWXYZ]', cleaned))
        if consonants > 0 and vowels / consonants < 0.1 and len(cleaned) > 8:
            return False, has_english, has_chinese  # Too few vowels = likely gibberish
    
    return True, has_english, has_chinese

def matchedBracketPos(str, currentPos):
    level=1
    for pos in range(currentPos+1, len(str)):
        if str[pos] in ['(', '（']:
            level=level+1
        elif str[pos] in [')', '）']:
            level=level-1
            if level == 0:
                return pos
    return -1

def string_has_chinese(question):
    return bool(re.search(r'[\u4e00-\u9fff]', question))
