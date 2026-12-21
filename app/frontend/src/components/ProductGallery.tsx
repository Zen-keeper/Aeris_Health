interface ProductGalleryProps {
  image: string;
  name: string;
}

export function ProductGallery({ image, name }: ProductGalleryProps) {
  return <img className="gallery" src={image} alt={name} />;
}
