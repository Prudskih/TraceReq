// Minimal DOM for request/state tests; browser checks cover real layout and controls.
class Element {
    constructor(tag) { this.tag=tag;this.children=[];this.textContent='';this._value='';this.options=[];this.hidden=false;this.multiple=false;this.className=''; }
    append(child) {this.children.push(child);child.parentNode=this;}
    prepend(child) {this.children.unshift(child);child.parentNode=this;}
    replaceChildren(...children) {this.children=[];if(this.tag==='select')this.options=[];children.forEach(child=>this.tag==='select'?this.add(child):this.append(child));}
    setAttribute(name,value) {this[name]=value;}
    add(option) {if(option.selected&&!this.multiple)this.options.forEach(item=>{item.selected=false;});this.options.push(option);if(this.options.length===1&&!this.multiple)option.selected=true;}
    get value() {return this.tag==='select'?(this.options.find(option=>option.selected)?.value||''):this._value;}
    set value(value) {if(this.tag==='select')this.options.forEach(option=>{option.selected=option.value===String(value);});else this._value=value;}
    get selectedOptions() {return this.options.filter(option=>option.selected);}
    querySelectorAll(selector) {return walk(this).slice(1).filter(child=>selector.split(',').some(part=>part.trim().startsWith('.')?child.className.split(' ').includes(part.trim().slice(1)):child.tag===part.trim()));}
    querySelector(selector) {return this.querySelectorAll(selector)[0]||null;}
    remove() {if(this.parentNode)this.parentNode.children=this.parentNode.children.filter(child=>child!==this);}
    focus() {}
    reportValidity() {return true;}
}
const walk=root=>[root,...(root.children||[]).flatMap(walk)];
const find=(root,tag,text)=>walk(root).find(item=>item.tag===tag&&(text===undefined||item.textContent===text));
const field=(root,label)=>find(root,'label',label).children[0];
function Option(text,value,defaultSelected,selected) {Object.assign(this,{text,value:String(value),selected:!!selected});}
module.exports={Element,walk,find,field,Option};
